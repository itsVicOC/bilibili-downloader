"""Small, replaceable Bilibili live API adapter. No media requests carry cookies."""

import re
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from bilibili_downloader.api.auth import filter_auth_cookies
from bilibili_downloader.api.client import USER_AGENT, BilibiliAPIError
from bilibili_downloader.api.wbi import WBIKeyCache, WBISigner
from bilibili_downloader.core.live_models import LiveQuality, LiveRoom, LiveStream
from bilibili_downloader.utils.network import (
    BILIBILI_RESOURCE_HOSTS,
    trusted_https_url,
)
from bilibili_downloader.utils.validators import is_short_link, resolve_short_url

BASE = "https://api.live.bilibili.com"
_WBI_KEYS = WBIKeyCache()


class LiveAccessError(ValueError):
    pass


@dataclass(frozen=True)
class FollowedLiveRoom:
    room_id: int
    author: str
    title: str
    status: int
    cover: str
    avatar: str


class BilibiliLiveClient:
    def __init__(self, auth_cookies=None, transport=None, *, wbi_cache=None, timeout=15):
        self._wbi_keys = wbi_cache if wbi_cache is not None else _WBI_KEYS
        self._client = httpx.Client(
            base_url=BASE,
            headers={"User-Agent": USER_AGENT, "Referer": "https://live.bilibili.com/"},
            cookies=filter_auth_cookies(auth_cookies),
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self):
        self._client.close()

    def get_followed_rooms(self, page: int) -> tuple[tuple[FollowedLiveRoom, ...], bool]:
        """Read the account's live directory, including offline rooms."""
        if not self._client.cookies.get("SESSDATA"):
            raise BilibiliAPIError(-101, "请先登录 B 站")
        data = self._get(
            "/xlive/web-ucenter/user/following",
            page=page, page_size=10, ignoreRecord=1, hit_ab="true",
        )
        items = data.get("list")
        if items is None and data.get("totalPage") == 0:
            items = []
        if not isinstance(items, list):
            raise LiveAccessError("直播关注列表暂不可用")
        rooms = []
        for item in items:
            if not isinstance(item, dict):
                continue
            room_id = str(item.get("roomid", ""))
            if not re.fullmatch(r"[0-9]{1,18}", room_id) or int(room_id) == 0:
                continue
            status = item.get("live_status")
            rooms.append(FollowedLiveRoom(
                int(room_id), str(item.get("uname") or ""), str(item.get("title") or ""),
                status if type(status) is int and status in (0, 1, 2) else -1,
                str(item.get("room_cover") or ""), str(item.get("face") or ""),
            ))
        total_pages = data.get("totalPage")
        has_more = page < total_pages if type(total_pages) is int else len(items) == 10
        return tuple(rooms), has_more

    def _get(self, endpoint, *, signed=False, **params):
        if not signed:
            return self._request(endpoint, params)
        for attempt in range(2):
            key = self._wbi_keys.get(self._fetch_wbi_keys)
            signed_params = WBISigner.sign({**params, "web_location": "444.8"}, key)
            try:
                return self._request(endpoint, signed_params)
            except BilibiliAPIError as exc:
                if exc.code != -352 or attempt:
                    raise
                self._wbi_keys.invalidate(key)

    def _fetch_wbi_keys(self):
        response = self._client.get("https://api.bilibili.com/x/web-interface/nav")
        response.raise_for_status()
        payload = response.json()
        # Anonymous nav responses use -101 but still supply public WBI keys.
        if payload.get("code") not in {0, -101}:
            raise BilibiliAPIError(
                payload.get("code", -1), payload.get("message", "签名密钥获取失败")
            )
        images = (payload.get("data") or {}).get("wbi_img") or {}
        return tuple(
            WBISigner.extract_key_from_url(str(images.get(name) or ""))
            for name in ("img_url", "sub_url")
        )

    def _request(self, endpoint, params):
        response = self._client.get(endpoint, params=params)
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != 0:
            raise BilibiliAPIError(
                payload.get("code", -1), payload.get("message", "直播接口错误")
            )
        data = payload.get("data")
        if not isinstance(data, dict):
            raise LiveAccessError("直播接口未返回有效房间信息")
        return data

    @staticmethod
    def parse_room_id(source: str) -> int:
        source = source.strip()
        if is_short_link(source):
            source = resolve_short_url(source) or ""
        if re.fullmatch(r"[0-9]{1,18}", source):
            room_id = int(source)
        else:
            parsed = urlparse(source)
            if (
                parsed.scheme not in {"http", "https"}
                or parsed.hostname != "live.bilibili.com"
                or parsed.username
                or parsed.password
                or parsed.port not in {None, 80, 443}
            ):
                raise ValueError("请输入直播间房间号、live.bilibili.com 链接或直播短链")
            match = re.fullmatch(r"/(?:blanc/)?([0-9]{1,18})/?", parsed.path)
            if not match:
                raise ValueError("直播间链接中缺少房间号")
            room_id = int(match[1])
        if room_id <= 0:
            raise ValueError("房间号必须大于 0")
        return room_id

    @staticmethod
    def _check_access(data):
        if data.get("is_locked") or data.get("is_hidden"):
            raise LiveAccessError("直播间不可访问或已被锁定")
        # The player API uses 1 for paid access; other feature tags also occur
        # on public rooms and are not access restrictions.
        paid = data.get("special_type") == 1 or 1 in (
            data.get("all_special_types") or []
        )
        if data.get("encrypted") or data.get("is_sp") or paid:
            raise LiveAccessError("首版不支持加密或付费特殊直播间")

    def get_status(self, room_id: int) -> LiveRoom:
        data = self._get("/room/v1/Room/room_init", id=room_id)
        self._check_access(data)
        return LiveRoom(
            room_id=data["room_id"],
            short_id=data.get("short_id", 0),
            uid=data.get("uid", 0),
            live_status=data.get("live_status", 0),
            live_time=str(data.get("live_time") or ""),
        )

    def resolve_room(self, source: str) -> LiveRoom:
        room = self.get_status(self.parse_room_id(source))
        return self.refresh_metadata(room)

    def refresh_metadata(self, room: LiveRoom) -> LiveRoom:
        data = self._get(
            "/xlive/web-room/v1/index/getInfoByRoom", signed=True, room_id=room.room_id
        )
        info = data.get("room_info") or {}
        self._check_access(info)
        room.title = str(info.get("title") or f"直播间 {room.room_id}")
        room.author = str(
            ((data.get("anchor_info") or {}).get("base_info") or {}).get("uname")
            or room.uid
        )
        return room

    def get_streams(self, room_id: int, quality: int = 0, *, prefer_av1: bool = False) -> list[LiveStream]:
        data = self._get(
            "/xlive/web-room/v2/index/getRoomPlayInfo",
            signed=True,
            room_id=room_id,
            protocol="0,1",
            format="0,1,2",
            codec="0,1,2" if prefer_av1 else "0",
            qn=quality or 30000,
            platform="web",
            ptype=8,
        )
        self._check_access(data)
        if data.get("live_status") != 1:
            return []
        play = (data.get("playurl_info") or {}).get("playurl") or {}
        qualities = [
            LiveQuality(qn=q["qn"], label=q["desc"]) for q in play.get("g_qn_desc", [])
        ]
        labels = {q.qn: q.label for q in qualities}
        streams = []
        for protocol in play.get("stream", []):
            for fmt in protocol.get("format", []):
                format_name = fmt.get("format_name")
                if (protocol.get("protocol_name"), format_name) not in {
                    ("http_stream", "flv"),
                    ("http_hls", "ts"),
                    ("http_hls", "fmp4"),
                }:
                    continue
                for codec in fmt.get("codec", []):
                    name = str(codec.get("codec_name", "")).lower()
                    if name in {"av1", "av01"}:
                        if not prefer_av1 or format_name not in {"flv", "fmp4"}:
                            continue
                        name = "av1"
                    elif name != "avc":
                        continue
                    qn = int(codec.get("current_qn", 0))
                    for address in codec.get("url_info", []):
                        url = f"{address.get('host', '')}{codec.get('base_url', '')}{address.get('extra', '')}"
                        try:
                            url = trusted_https_url(
                                url, BILIBILI_RESOURCE_HOSTS, upgrade_http=True
                            )
                        except ValueError:
                            # A bad CDN candidate must not hide valid alternatives.
                            continue
                        streams.append(
                            LiveStream(
                                url=url,
                                format=format_name,
                                codec=name,
                                quality=qn,
                                quality_label=labels.get(qn, str(qn)),
                                qualities=qualities,
                                warning=f"请求画质 {quality}，实际为 {labels.get(qn, qn)}"
                                if quality and qn != quality
                                else "",
                            )
                        )
        return sorted(
            streams,
            key=lambda s: (s.codec != "av1", -s.quality, {"flv": 0, "ts": 1, "fmp4": 2}[s.format]),
        )
