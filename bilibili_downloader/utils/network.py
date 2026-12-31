"""Network boundary helpers for URLs supplied by remote API responses."""

from urllib.parse import urljoin, urlparse

import httpx

BILIBILI_WEB_HOSTS = ("bilibili.com", "b23.tv")
BILIBILI_RESOURCE_HOSTS = (
    "bilibili.com",
    "bilivideo.com",
    "bilivideo.cn",
    "hdslb.com",
    "edge.mountaintoys.cn",
    "v.smtcdns.net",
    "upos-hz-mirrorakam.akamaized.net",
)


class UntrustedResourceURLError(ValueError):
    """Raised when a remote response points outside the trusted URL boundary."""


class MediaAddressError(UntrustedResourceURLError):
    """A media candidate or its redirect cannot be used for this transfer."""


def _matches_domain(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def trusted_media_url(url: str, *, base: str | None = None) -> str:
    """Validate a media URL, including relative redirects, before each request."""
    try:
        if base is not None:
            url = urljoin(base, url)
        if url.startswith("//"):
            url = "https:" + url
        parsed = urlparse(url)
        port = parsed.port
        target = httpx.URL(url)
    except (ValueError, httpx.InvalidURL):
        raise MediaAddressError("媒体下载地址格式无效。") from None

    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or parsed.username is not None:
        raise MediaAddressError("媒体下载地址必须为不含凭据的 HTTPS 地址。")
    if (
        target.scheme != "https" or target.userinfo
        or target.host.lower().rstrip(".") != host
        or target.port != (None if port == 443 else port)
    ):
        raise MediaAddressError("媒体下载地址格式无效。")
    if not any(_matches_domain(host, domain) for domain in BILIBILI_RESOURCE_HOSTS):
        raise MediaAddressError("不受信任的媒体下载域名。")
    if port not in (None, 443):
        domain = {8082: "bilivideo.cn", 4483: "edge.mountaintoys.cn"}.get(port)
        if not domain or not _matches_domain(host, domain):
            raise MediaAddressError(f"该媒体域名不支持 HTTPS 端口 {port}。")
    return url


def trusted_https_url(
    url: str,
    allowed_domains: tuple[str, ...],
    *,
    upgrade_http: bool = False,
) -> str:
    """Return a normalized HTTPS URL or raise for an untrusted destination."""
    if url.startswith("//"):
        url = "https:" + url
    elif upgrade_http and url.lower().startswith("http://"):
        # Some Bilibili metadata still returns HTTP resource URLs. Upgrade the
        # scheme before validation so no plaintext request is ever sent.
        url = "https://" + url[7:]
    parsed = urlparse(url)
    hostname = (parsed.hostname or "").lower().rstrip(".")
    if (
        parsed.scheme != "https"
        or not hostname
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise UntrustedResourceURLError("仅允许不含凭据的 HTTPS 地址")
    if not any(_matches_domain(hostname, domain) for domain in allowed_domains):
        raise UntrustedResourceURLError(f"不受信任的网络目标：{hostname}")
    return url
