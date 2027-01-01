"""Bilibili API client for video metadata and playback URLs."""

import logging
import threading
import time
from concurrent.futures import Future
from typing import Mapping, Optional

import httpx

from bilibili_downloader.api import endpoints as ep
from bilibili_downloader.api.auth import AuthCookieBundle, filter_auth_cookies
from bilibili_downloader.api.endpoints import USER_AGENT
from bilibili_downloader.api.pgc import (
    BangumiAccessError,
    BangumiAccessReason,
    extract_assigned_json,
    find_bangumi_episode,
    normalize_pgc_playurl,
    parse_bangumi_collection,
)
from bilibili_downloader.api.wbi import WBISigner
from bilibili_downloader.core.models import (
    ContentCollection,
    ContentFailure,
    ContentKind,
    StreamInfo,
    SubtitleInfo,
    VideoInfo,
    VideoPage,
    VideoQuality,
)
from bilibili_downloader.core.resolve_control import ResolveControl
from bilibili_downloader.utils.network import BILIBILI_RESOURCE_HOSTS, trusted_https_url

logger = logging.getLogger(__name__)

FNVAL_DASH = 16
FNVAL_HDR = 64
FNVAL_4K = 128
FNVAL_DOLBY_AUDIO = 256
FNVAL_DOLBY_VIDEO = 512
FNVAL_8K = 1024
FNVAL_AV1 = 2048


class BilibiliAPIClient:
    """HTTP client for Bilibili APIs with WBI signing and cookie management."""

    WBI_CACHE_TTL = 24 * 3600  # 24 hours

    def __init__(
        self,
        sessdata: Optional[str] = None,
        auth_cookies: Optional[Mapping[str, str] | AuthCookieBundle] = None,
        *,
        resolve_control: ResolveControl | None = None,
        request_timeout: float = 30.0,
        prepare_async: bool = False,
    ):
        self._resolve_control = resolve_control or ResolveControl()
        cookies = filter_auth_cookies(
            auth_cookies.cookies
            if isinstance(auth_cookies, AuthCookieBundle)
            else auth_cookies
        )
        if sessdata and "SESSDATA" not in cookies:
            cookies["SESSDATA"] = sessdata
        options = dict(
            base_url=ep.BASE_URL,
            headers={
                "User-Agent": USER_AGENT,
                "Referer": "https://www.bilibili.com/",
            },
            cookies=cookies,
            timeout=request_timeout,
            http2=True,
        )
        self._http_lock = threading.Lock()
        self._http_closed = False
        self._http_options = options
        self._http = None
        if not prepare_async:
            self._http = httpx.Client(**options)
        self._wbi_signer = WBISigner()
        self._wbi_mixin_key: Optional[str] = None
        self._wbi_cached_at: Optional[float] = None
        self._wbi_lock = threading.Lock()
        self._auth_cookies = cookies

    def prepare_http(self):
        """Start TLS preparation without making interpreter shutdown join the worker."""
        with self._http_lock:
            if self._http is not None or self._http_closed:
                return
            pending = Future()
            self._http = pending
            try:
                threading.Thread(target=self._prepare, args=(pending,),
                                 name="BiliFlowHTTP", daemon=True).start()
            except RuntimeError:
                self._http = None  # First use can still initialize synchronously.

    def _prepare(self, pending):
        try:
            client = httpx.Client(**self._http_options)
            with self._http_lock:
                if self._http_closed:
                    client.close()
                pending.set_result(client)
        except Exception as exc:
            pending.set_exception(exc)

    @property
    def _client(self):
        with self._http_lock:
            client = self._http
            create = client is None
            if create:
                if self._http_closed:
                    raise RuntimeError("API client is closed")
                self._http = client = Future()
        if create:
            self._prepare(client)
        return client.result() if isinstance(client, Future) else client

    @_client.setter
    def _client(self, client):
        self._http = client

    @property
    def sessdata(self) -> Optional[str]:
        return self._auth_cookies.get("SESSDATA")

    @sessdata.setter
    def sessdata(self, value: str):
        self._auth_cookies["SESSDATA"] = value
        self._client.cookies.set("SESSDATA", value)

    @property
    def auth_cookies(self) -> dict[str, str]:
        """Return a defensive copy of the allow-listed authentication bundle."""
        return dict(self._auth_cookies)

    @auth_cookies.setter
    def auth_cookies(self, value: Mapping[str, str] | AuthCookieBundle):
        cookies = filter_auth_cookies(
            value.cookies if isinstance(value, AuthCookieBundle) else value
        )
        self._auth_cookies = cookies
        self._client.cookies.clear()
        for name, cookie_value in cookies.items():
            self._client.cookies.set(name, cookie_value)

    # -- WBI Management --

    def _ensure_wbi_keys(self) -> None:
        """Fetch and cache WBI mixin key if expired."""
        now = time.time()
        if self._wbi_mixin_key and self._wbi_cached_at:
            if now - self._wbi_cached_at < self.WBI_CACHE_TTL:
                return

        with self._wbi_lock:
            # Double-checked locking: another thread may have refreshed while we waited
            now = time.time()
            if self._wbi_mixin_key and self._wbi_cached_at:
                if now - self._wbi_cached_at < self.WBI_CACHE_TTL:
                    return

            resp = self._client.get(ep.NAV_ENDPOINT)
            resp.raise_for_status()
            data = resp.json()

            # Nav may return -101 (not logged in) but still provide WBI keys
            wbi_img = data.get("data", {}).get("wbi_img", {})
            if not wbi_img.get("img_url"):
                raise RuntimeError(f"Failed to fetch WBI keys: {data.get('message')}")
            img_key = self._wbi_signer.extract_key_from_url(wbi_img["img_url"])
            sub_key = self._wbi_signer.extract_key_from_url(wbi_img["sub_url"])
            self._wbi_mixin_key = self._wbi_signer.compute_mixin_key(img_key, sub_key)
            self._wbi_cached_at = now

    def _retry_on_wbi_error(self, action):
        """Execute an API call, refreshing WBI keys on -352 errors.

        Args:
            action: Callable that takes no args and returns parsed data.
                  Must rebuild signed params internally on each call.

        Returns:
            Parsed response data.
        """
        try:
            return action()
        except BilibiliAPIError as e:
            if e.code != -352:
                raise
            # WBI signature expired/invalid — refresh keys and retry once
            logger.warning("WBI signature error (-352), refreshing keys")
            with self._wbi_lock:
                self._wbi_mixin_key = None
                self._wbi_cached_at = None
            return action()

    def _sign_params(self, params: dict) -> dict:
        """Apply WBI signature to query parameters."""
        if self._wbi_mixin_key is None:
            self._ensure_wbi_keys()
        return self._wbi_signer.sign(params, self._wbi_mixin_key)

    @staticmethod
    def _parse_response(resp: httpx.Response) -> dict:
        """Parse API response, raise on error."""
        resp.raise_for_status()
        data = resp.json()
        code = data.get("code", -1)
        if code != 0:
            raise BilibiliAPIError(code, data.get("message", "Unknown error"))
        return data.get("data") or {}

    # -- API Methods --

    @staticmethod
    def get_video_ranking() -> dict:
        """Fetch the public ranking with a separate, anonymous HTTP session."""
        with httpx.Client(base_url=ep.BASE_URL, timeout=6.0) as guest:
            response = guest.get(
                ep.VIDEO_RANKING_ENDPOINT,
                params={"rid": 0, "type": "all", "web_location": "333.934"},
                headers={"User-Agent": USER_AGENT, "Referer": ep.VIDEO_RANKING_PAGE},
            )
            return BilibiliAPIClient._parse_response(response)

    def get_following_video_feed(self, offset: str = "") -> dict:
        """Read one page of the signed-in account's video feed."""
        return self._get_following_feed("video", offset)

    def get_following_feed(self, offset: str = "") -> dict:
        """Read updates and submissions from the signed-in account's feed."""
        return self._get_following_feed("all", offset)

    def _get_following_feed(self, feed_type: str, offset: str) -> dict:
        if not self.sessdata:
            raise BilibiliAPIError(-101, "请先登录 B 站")
        params = {
            "type": feed_type,
            "web_location": "333.1365",
            "features": "itemOpusStyle,listOnlyfans,opusBigCover,onlyfansVote,decorationCard,onlyfansAssetsV2,forwardListHidden,ugcDelete",
        }
        if offset:
            params["offset"] = offset
        response = self._client.get(
            ep.FOLLOWING_FEED_ENDPOINT,
            params=params,
            headers={"Referer": ep.FOLLOWING_FEED_PAGE, "Origin": ep.FOLLOWING_FEED_PAGE.rstrip("/")},
            timeout=6.0,
        )
        return self._parse_response(response)

    def get_created_favorite_folders(self, mid: int) -> dict:
        if not self.sessdata:
            raise BilibiliAPIError(-101, "请先登录 B 站")
        response = self._client.get(
            ep.CREATED_FAVORITE_FOLDERS_ENDPOINT,
            params={"up_mid": mid},
            headers={"Referer": f"https://space.bilibili.com/{mid}/favlist"},
        )
        return self._parse_response(response)

    def get_following_accounts(self, mid: int, page: int, page_size: int) -> dict:
        if not self.sessdata:
            raise BilibiliAPIError(-101, "请先登录 B 站")
        response = self._client.get(
            ep.FOLLOWING_ACCOUNTS_ENDPOINT,
            params={"vmid": mid, "pn": page, "ps": page_size, "order": "desc", "order_type": "attention"},
            headers={"Referer": f"https://space.bilibili.com/{mid}/relation/follow"},
        )
        return self._parse_response(response)

    def get_space_collections(self, mid: int, page: int, page_size: int) -> dict:
        response = self._client.get(
            ep.SPACE_COLLECTIONS_ENDPOINT,
            params={"mid": mid, "page_num": page, "page_size": page_size},
            headers={"Referer": f"https://space.bilibili.com/{mid}/lists"},
        )
        return self._parse_response(response)

    def get_video_season_metadata(self, *, bvid: str = "", aid: int = 0) -> tuple[object, object]:
        """Read the owner and embedded UGC season without resolving its episodes."""
        data = self._get_view_data({"bvid": bvid} if bvid else {"aid": aid})
        owner = data.get("owner")
        return (owner.get("mid") if isinstance(owner, dict) else None), data.get("ugc_season")

    def get_video_info(self, bvid: str) -> VideoInfo:
        """Fetch video metadata by BV number from /x/web-interface/view."""

        data = self._get_view_data({"bvid": bvid})
        return _parse_video_info(bvid, data)

    def _get_view_data(self, identity: dict) -> dict:
        """Fetch raw view data for a BV or AV identity."""

        def _fetch():
            params = self._sign_params(identity)
            resp = self._client.get(ep.VIEW_ENDPOINT, params=params)
            return self._parse_response(resp)

        return self._retry_on_wbi_error(_fetch)

    def get_video_info_by_aid(self, aid: int) -> VideoInfo:
        """Fetch video metadata by AV/AID number from /x/web-interface/view."""

        data = self._get_view_data({"aid": aid})
        return _parse_video_info(data.get("bvid", ""), data)

    def get_bangumi_episode(self, ep_id: int) -> VideoInfo:
        """Resolve one mainland PGC episode using its canonical season data."""
        source_url = f"https://www.bilibili.com/bangumi/play/ep{ep_id}"
        data = self._get_pgc_season_data({"ep_id": ep_id})
        return find_bangumi_episode(
            parse_bangumi_collection(data, source_url), ep_id
        )

    def get_bangumi_season(self, season_id: int) -> ContentCollection:
        """Resolve main and extra sections for one PGC season."""
        source_url = f"https://www.bilibili.com/bangumi/play/ss{season_id}"
        data = self._get_pgc_season_data({"season_id": season_id})
        if not data.get("section"):
            try:
                response = self._client.get(
                    ep.PGC_SECTION_ENDPOINT,
                    params={"season_id": season_id},
                )
                section_data = self._parse_pgc_response(response)
                sections = section_data.get("section") or section_data.get("sections")
                main_section = section_data.get("main_section") or {}
                if not data.get("episodes") and main_section.get("episodes"):
                    data = {**data, "episodes": main_section["episodes"]}
                if sections:
                    data = {**data, "section": sections}
            except (httpx.HTTPError, BilibiliAPIError):
                logger.info("PGC section fallback unavailable for ss%s", season_id)
        return parse_bangumi_collection(data, source_url)

    def get_bangumi_media(self, media_id: int) -> ContentCollection:
        """Resolve an md page without executing remote page scripts."""
        page_url = f"https://www.bilibili.com/bangumi/media/md{media_id}"
        response = self._client.get(page_url)
        response.raise_for_status()
        if len(response.content) > 2 * 1024 * 1024:
            raise RuntimeError("番剧媒体页超过安全解析大小限制")
        initial = extract_assigned_json(response.text, "window.__INITIAL_STATE__") or {}
        media_info = initial.get("mediaInfo") or initial.get("media_info") or {}
        season_id = int(
            media_info.get("season_id")
            or initial.get("season_id")
            or initial.get("seasonId")
            or 0
        )
        if not season_id:
            raise RuntimeError(f"无法从 md{media_id} 页面识别季度")
        collection = self.get_bangumi_season(season_id)
        return collection.model_copy(update={"source_url": page_url}, deep=True)

    def _get_pgc_season_data(self, params: dict) -> dict:
        response = self._client.get(ep.PGC_SEASON_ENDPOINT, params=params)
        return self._parse_pgc_response(response)

    def _parse_pgc_response(self, response: httpx.Response) -> dict:
        response.raise_for_status()
        payload = response.json()
        code = int(payload.get("code", -1))
        if code != 0:
            raise BilibiliAPIError(code, payload.get("message", "Unknown error"))
        data = payload.get("result") or payload.get("data") or {}
        return data if isinstance(data, dict) else {}

    def get_favorite_page(self, media_id: int, page: int = 1, page_size: int = 20) -> dict:
        response = self._client.get(
            ep.FAVORITE_LIST_ENDPOINT,
            params={
                "media_id": media_id, "pn": page, "ps": page_size,
                "order": "mtime", "type": 0, "platform": "web",
            },
        )
        return self._parse_response(response)

    def get_favorite_collection(
        self,
        media_id: int,
        source_url: str = "",
    ) -> ContentCollection:
        """Resolve every page of a public or account-accessible favorite list."""
        entries = []
        title = f"收藏夹 {media_id}"
        page = 1
        while True:
            self._resolve_control.checkpoint(f"读取收藏夹第 {page} 页", len(entries))
            data = self.get_favorite_page(media_id, page)
            info = data.get("info") or {}
            title = info.get("title") or title
            entries.extend(data.get("medias") or [])
            self._resolve_control.checkpoint("读取收藏夹列表", len(entries), int(info.get("media_count") or 0))
            if not data.get("has_more"):
                break
            page += 1
            if page > 100:
                raise RuntimeError("收藏夹分页过多，已停止解析")
        return self._collection_from_entries(
            title, "favorite", source_url, entries
        )

    def get_series_collection(
        self,
        mid: int,
        series_id: int,
        source_url: str = "",
    ) -> ContentCollection:
        """Resolve an UP owner's series list."""
        entries = []
        page = 1
        total = None
        while total is None or len(entries) < total:
            self._resolve_control.checkpoint(f"读取系列第 {page} 页", len(entries), total or 0)
            response = self._client.get(
                ep.SERIES_ARCHIVES_ENDPOINT,
                params={
                    "mid": mid,
                    "series_id": series_id,
                    "pn": page,
                    "ps": 30,
                    "only_normal": "true",
                    "sort": "asc",
                },
            )
            data = self._parse_response(response)
            batch = data.get("archives") or []
            entries.extend(batch)
            page_info = data.get("page") or {}
            total = int(page_info.get("total") or len(entries))
            if not batch or len(entries) >= total:
                break
            page += 1
            if page > 100:
                raise RuntimeError("系列分页过多，已停止解析")
        title = (data.get("meta") or {}).get("name") or f"系列 {series_id}"
        return self._collection_from_entries(title, "series", source_url, entries)

    def get_season_page(self, mid: int, season_id: int, page: int = 1, page_size: int = 30) -> dict:
        response = self._client.get(
            ep.SEASON_ARCHIVES_ENDPOINT,
            params={
                "mid": mid, "season_id": season_id, "page_num": page,
                "page_size": page_size, "sort_reverse": "false",
            },
        )
        return self._parse_response(response)

    def get_season_collection(
        self,
        mid: int,
        season_id: int,
        source_url: str = "",
    ) -> ContentCollection:
        """Resolve an UP owner's UGC season/collection."""
        entries = []
        page = 1
        while True:
            self._resolve_control.checkpoint(f"读取合集第 {page} 页", len(entries))
            data = self.get_season_page(mid, season_id, page)
            batch = data.get("archives") or []
            entries.extend(batch)
            page_info = data.get("page") or {}
            total = int(page_info.get("total") or len(entries))
            if not batch or len(entries) >= total:
                break
            page += 1
            if page > 100:
                raise RuntimeError("合集分页过多，已停止解析")
        title = (data.get("meta") or {}).get("name") or f"合集 {season_id}"
        return self._collection_from_entries(title, "season", source_url, entries)

    def get_video_season_collection(
        self,
        bvid: str,
        source_url: str = "",
    ) -> ContentCollection:
        """Resolve the UGC season embedded in a video detail response."""
        data = self._get_view_data({"bvid": bvid})
        season = data.get("ugc_season") or {}
        entries = []
        for section in season.get("sections") or []:
            entries.extend(section.get("episodes") or [])
        if not entries:
            raise RuntimeError("该视频没有可解析的合集内容")
        title = season.get("title") or data.get("title") or "视频合集"
        return self._collection_from_entries(title, "season", source_url, entries)

    def _collection_from_entries(
        self,
        title: str,
        source_type: str,
        source_url: str,
        entries: list[dict],
    ) -> ContentCollection:
        from bilibili_downloader.core.errors import user_error_message

        items = []
        errors = []
        failures = []
        seen = set()
        for index, entry in enumerate(entries):
            self._resolve_control.checkpoint("解析作品", index, len(entries))
            bvid = entry.get("bvid") if isinstance(entry, dict) else ""
            if not bvid:
                failure = ContentFailure(
                    url=source_url, title=(entry.get("title") or "失效条目") if isinstance(entry, dict) else "失效条目",
                    error="条目缺少作品编号，可能已失效；可重试所属来源。",
                )
                failures.append(failure)
                errors.append(f"{failure.title}：{failure.error}")
                self._resolve_control.failure_ready(failure)
                continue
            if bvid in seen:
                continue
            seen.add(bvid)
            try:
                info = self.get_video_info(bvid)
            except (BilibiliAPIError, httpx.HTTPError) as exc:
                errors.append(f"{bvid}：{user_error_message(exc)}")
                failure = ContentFailure(url=f"https://www.bilibili.com/video/{bvid}", title=entry.get("title") or bvid, error=user_error_message(exc))
                failures.append(failure)
                self._resolve_control.failure_ready(failure)
                continue
            items.append(
                info.model_copy(
                    update={
                        "source_url": source_url,
                        "source_type": source_type,
                        "collection_title": title,
                    },
                    deep=True,
                )
            )
            self._resolve_control.item_ready(items[-1])
        self._resolve_control.checkpoint("作品读取完成", len(entries), len(entries))
        return ContentCollection(
            title=title,
            source_type=source_type,
            source_url=source_url,
            items=items,
            errors=errors,
            failures=failures,
        )

    def get_play_url(
        self,
        bvid: str,
        cid: int,
        quality: VideoQuality = VideoQuality.Q1080P,
        need_hdr: bool = False,
        need_dolby: bool = False,
        preferred_codec: Optional[int] = None,
        discover_all: bool = False,
    ) -> dict:
        """Fetch playback URLs for video and audio streams.

        Returns dict with 'video_streams', 'audio_streams', 'dash' raw data.
        """
        fnval = _build_fnval(
            quality,
            preferred_codec=preferred_codec,
            need_hdr=need_hdr,
            need_dolby=need_dolby,
            discover_all=discover_all,
        )

        def _fetch():
            params = {
                "bvid": bvid,
                "cid": cid,
                "qn": quality.value,
                "fnval": fnval,
                "fourk": 1,
            }
            signed = self._sign_params(params)
            resp = self._client.get(ep.PLAYURL_ENDPOINT, params=signed)
            data = self._parse_response(resp)
            return _parse_playurl(data)

        return self._retry_on_wbi_error(_fetch)

    def get_play_url_for(
        self,
        info: VideoInfo,
        quality: VideoQuality = VideoQuality.Q1080P,
        need_hdr: bool = False,
        need_dolby: bool = False,
        preferred_codec: Optional[int] = None,
        discover_all: bool = False,
    ) -> dict:
        """Dispatch playback lookup while keeping UGC callers compatible."""
        if info.content_kind == ContentKind.BANGUMI_EPISODE:
            return self.get_pgc_play_url(
                info,
                quality=quality,
                need_hdr=need_hdr,
                need_dolby=need_dolby,
                preferred_codec=preferred_codec,
                discover_all=discover_all,
            )
        return self.get_play_url(
            info.bvid,
            info.cid,
            quality=quality,
            need_hdr=need_hdr,
            need_dolby=need_dolby,
            preferred_codec=preferred_codec,
            discover_all=discover_all,
        )

    def get_pgc_play_url(
        self,
        info: VideoInfo,
        quality: VideoQuality = VideoQuality.Q1080P,
        need_hdr: bool = False,
        need_dolby: bool = False,
        preferred_codec: Optional[int] = None,
        discover_all: bool = False,
    ) -> dict:
        """Fetch a fresh authorized PGC DASH URL and reject previews."""
        if not info.episode_id:
            raise ValueError("番剧播放请求缺少 episode_id")
        fnval = _build_fnval(
            quality,
            preferred_codec=preferred_codec,
            need_hdr=need_hdr,
            need_dolby=need_dolby,
            discover_all=discover_all,
        )
        params = {
            "ep_id": info.episode_id,
            "cid": info.cid,
            "qn": quality.value,
            "fnval": fnval,
            "fourk": 1,
        }
        response = self._client.get(
            ep.PGC_PLAYURL_ENDPOINT,
            params=params,
            headers={"Referer": info.canonical_url},
        )
        response.raise_for_status()
        payload = response.json()
        try:
            video_info, _ = normalize_pgc_playurl(payload)
        except BangumiAccessError as exc:
            if exc.reason != BangumiAccessReason.UNAVAILABLE:
                raise
            video_info = self._get_pgc_page_playurl(info)
        return _parse_playurl(video_info)

    def _get_pgc_page_playurl(self, info: VideoInfo) -> dict:
        response = self._client.get(
            info.canonical_url,
            headers={"Referer": info.canonical_url},
        )
        response.raise_for_status()
        if len(response.content) > 3 * 1024 * 1024:
            raise BangumiAccessError(
                BangumiAccessReason.UNAVAILABLE,
                "番剧页面超过安全解析大小限制。",
            )
        for marker in (
            "window.__playurlSSRData__",
            "window.__playurlSSRData",
            '"playurlSSRData"',
        ):
            payload = extract_assigned_json(response.text, marker)
            if payload:
                video_info, _ = normalize_pgc_playurl(payload)
                return video_info
        raise BangumiAccessError(
            BangumiAccessReason.UNAVAILABLE,
            "平台未提供可下载的完整、未加密媒体流。",
        )

    def get_subtitle_tracks(
        self,
        bvid: str,
        cid: int,
        aid: int = 0,
    ) -> list[SubtitleInfo]:
        """Fetch subtitle tracks for a specific page."""

        def _fetch():
            identity = {"bvid": bvid} if bvid else {"aid": aid}
            params = self._sign_params({**identity, "cid": cid})
            resp = self._client.get(ep.PLAYER_INFO_ENDPOINT, params=params)
            return self._parse_response(resp)

        data = self._retry_on_wbi_error(_fetch)
        # A successful HTTP/API response is not evidence of the requested page.
        if (data.get("cid") != cid or (bvid and data.get("bvid") != bvid)
                or (not bvid and data.get("aid") != aid)):
            raise ValueError("字幕接口返回的视频身份不符，已停止保存字幕；请重新解析后重试。")
        subtitles = (data.get("subtitle") or {}).get("subtitles") or []
        if any(isinstance(entry, dict) and entry.get("subtitle_url")
               and not (entry.get("id_str") or entry.get("id")) for entry in subtitles):
            raise ValueError("字幕接口缺少轨道标识，已停止保存字幕；请稍后重试。")
        return [
            SubtitleInfo(
                lan=entry.get("lan", ""),
                lan_doc=entry.get("lan_doc", ""),
                url=entry.get("subtitle_url", ""),
                track_id=str(entry.get("id_str") or entry.get("id") or ""),
            )
            for entry in subtitles
            if isinstance(entry, dict) and entry.get("subtitle_url")
        ]

    def get_danmaku_xml(self, cid: int) -> bytes:
        """Download danmaku in XML format."""
        url = ep.DANMAKU_XML_URL.format(cid=cid)
        resp = self._client.get(url)
        resp.raise_for_status()
        return resp.content

    def get_subtitle_json(self, subtitle_url: str) -> dict:
        """Download subtitle JSON from direct URL."""
        subtitle_url = trusted_https_url(subtitle_url, BILIBILI_RESOURCE_HOSTS)
        # Authentication cookies are intentionally never sent to resource/CDN
        # hosts. Subtitle URLs are fetched through an isolated cookie-less client.
        with httpx.Client(
            headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
            timeout=30.0,
        ) as resource_client:
            resp = resource_client.get(subtitle_url)
            resp.raise_for_status()
            return resp.json()

    def get_nav_info(self) -> dict:
        """Get user navigation info from /x/web-interface/nav.

        Returns dict with 'isLogin', 'uname', 'mid', 'face', etc.
        Returns empty dict if not logged in.
        """
        resp = self._client.get(ep.NAV_ENDPOINT)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") == 0 and data.get("data"):
            return data["data"]
        return {}

    def get_page_list(self, bvid: str) -> list[VideoPage]:
        """Get page list for multi-part videos."""
        params = {"bvid": bvid}
        params = self._sign_params(params)
        resp = self._client.get(ep.PAGELIST_ENDPOINT, params=params)
        data = self._parse_response(resp)
        return [
            VideoPage(
                cid=p["cid"],
                page=p["page"],
                part=p.get("part", f"P{p['page']}"),
                duration=p.get("duration", 0),
            )
            for p in data
        ]

    def close(self):
        """Close the underlying HTTP client."""
        with self._http_lock:
            if self._http_closed:
                return
            self._http_closed = True
            client = self._http
            if isinstance(client, Future):
                if not client.done() or client.exception() is not None:
                    return
                client = client.result()
        if client is not None:
            client.close()


def _parse_video_info(bvid: str, data: dict) -> VideoInfo:
    """Parse /x/web-interface/view response into VideoInfo."""
    pages = []
    for p in data.get("pages", []):
        pages.append(VideoPage(
            cid=p["cid"],
            page=p["page"],
            part=p.get("part", f"P{p['page']}"),
            duration=p.get("duration", 0),
        ))

    subtitle_list = []
    for s in data.get("subtitle", {}).get("subtitles", []):
        subtitle_list.append(SubtitleInfo(
            lan=s.get("lan", ""),
            lan_doc=s.get("lan_doc", ""),
            url=s.get("subtitle_url", ""),
        ))

    owner = data.get("owner", {})
    return VideoInfo(
        bvid=data.get("bvid") or bvid,
        cid=data.get("cid", 0),
        aid=data.get("aid", 0),
        title=data.get("title", ""),
        desc=data.get("desc", ""),
        duration=data.get("duration", 0),
        author=owner.get("name", ""),
        owner_name=owner.get("name", ""),
        cover_url=data.get("pic", ""),
        pages=pages or [VideoPage(cid=data.get("cid", 0), page=1, part="")],
        subtitle_list=subtitle_list,
        pubdate=data.get("pubdate", 0),
    )


def _parse_playurl(data: dict) -> dict:
    """Parse /x/player/playurl response into stream info."""
    dash = data.get("dash") or {}
    video_streams = []
    audio_streams = []

    for stream in dash.get("video") or []:
        if isinstance(stream, dict):
            video_streams.append(_parse_stream_info(stream, "video/mp4", 7))

    audio_entries = list(dash.get("audio") or [])
    dolby_audio = (dash.get("dolby") or {}).get("audio") or []
    audio_entries.extend(dolby_audio if isinstance(dolby_audio, list) else [dolby_audio])
    flac_audio = (dash.get("flac") or {}).get("audio") or []
    audio_entries.extend(flac_audio if isinstance(flac_audio, list) else [flac_audio])

    seen_audio = set()
    for stream in audio_entries:
        if not isinstance(stream, dict):
            continue
        parsed = _parse_stream_info(stream, "audio/mp4", 0)
        identity = (parsed.id, parsed.base_url)
        if identity not in seen_audio:
            seen_audio.add(identity)
            audio_streams.append(parsed)

    return {
        "video_streams": video_streams,
        "audio_streams": audio_streams,
        "has_dolby": bool((dash.get("dolby") or {}).get("audio", [])),
        "has_hdr": any(stream.id == VideoQuality.QHDR.value for stream in video_streams),
        "raw_dash": dash,
    }


def _parse_stream_info(data: dict, default_mime: str, default_codec: int) -> StreamInfo:
    """Parse both snake_case and camelCase DASH response variants."""
    return StreamInfo(
        id=data.get("id", 0),
        base_url=data.get("base_url") or data.get("baseUrl") or "",
        backup_url=data.get("backup_url") or data.get("backupUrl") or [],
        codecid=data.get("codecid", default_codec),
        bandwidth=data.get("bandwidth", 0),
        mime_type=data.get("mime_type") or data.get("mimeType") or default_mime,
    )


def _build_fnval(
    quality: VideoQuality,
    preferred_codec: Optional[int] = None,
    need_hdr: bool = False,
    need_dolby: bool = False,
    discover_all: bool = False,
) -> int:
    """Build the documented Bilibili DASH capability bitmask."""
    fnval = FNVAL_DASH
    if discover_all:
        return fnval | FNVAL_HDR | FNVAL_4K | FNVAL_DOLBY_AUDIO | FNVAL_DOLBY_VIDEO | FNVAL_8K | FNVAL_AV1

    if quality == VideoQuality.Q4K:
        fnval |= FNVAL_4K
    elif quality == VideoQuality.QHDR or need_hdr:
        fnval |= FNVAL_HDR
    elif quality == VideoQuality.Q_DOLBY or need_dolby:
        fnval |= FNVAL_DOLBY_AUDIO | FNVAL_DOLBY_VIDEO
    elif quality == VideoQuality.Q8K:
        fnval |= FNVAL_8K

    if preferred_codec == 13:
        fnval |= FNVAL_AV1
    return fnval


class BilibiliAPIError(Exception):
    """Bilibili API error with error code."""

    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message
        super().__init__(f"Bilibili API error [{code}]: {message}")
