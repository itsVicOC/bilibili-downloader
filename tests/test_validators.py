"""Tests for URL validators."""

import pytest

from bilibili_downloader.utils.network import (
    BILIBILI_RESOURCE_HOSTS,
    MediaAddressError,
    UntrustedResourceURLError,
    trusted_https_url,
    trusted_media_url,
)
from bilibili_downloader.utils.validators import (
    extract_aid,
    extract_bangumi_id,
    extract_bvid,
    is_bilibili_url,
    sanitize_filename,
)


class TestExtractBVID:
    def test_raw_bv_number(self):
        assert extract_bvid("BV1GJ411x7h7") == "BV1GJ411x7h7"

    def test_lowercase_bv(self):
        assert extract_bvid("bv1GJ411x7h7") == "BV1GJ411x7h7"

    def test_full_url(self):
        assert extract_bvid("https://www.bilibili.com/video/BV1GJ411x7h7") == "BV1GJ411x7h7"

    def test_mobile_url(self):
        assert extract_bvid("https://m.bilibili.com/video/BV1GJ411x7h7") == "BV1GJ411x7h7"

    def test_url_with_params(self):
        result = extract_bvid("https://www.bilibili.com/video/BV1GJ411x7h7?p=1&vd_source=xxx")
        assert result == "BV1GJ411x7h7"

    def test_invalid_returns_none(self):
        assert extract_bvid("not_a_bv_number") is None
        assert extract_bvid("https://youtube.com/watch?v=abc") is None
        assert extract_bvid("https://example.com/BV1GJ411x7h7") is None
        assert extract_bvid("prefix BV1GJ411x7h7 suffix") is None


class TestExtractAID:
    def test_raw_av_number(self):
        assert extract_aid("av123456") == 123456

    def test_av_in_url(self):
        assert extract_aid("https://www.bilibili.com/video/av123456") == 123456

    def test_invalid_returns_none(self):
        assert extract_aid("not_an_av_number") is None
        assert extract_aid("https://example.com/video/av123456") is None


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("ep123", ("ep", 123)),
        ("https://www.bilibili.com/bangumi/play/ep123", ("ep", 123)),
        ("https://m.bilibili.com/bangumi/play/ss456?from=search", ("ss", 456)),
        ("https://www.bilibili.com/bangumi/media/md789", ("md", 789)),
    ],
)
def test_extract_bangumi_id(source, expected):
    assert extract_bangumi_id(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "http://www.bilibili.com/bangumi/play/ep123",
        "https://www.bilibili.com.example.org/bangumi/play/ep123",
        "https://www.bilibili.com/cheese/play/ep123",
        "https://www.bilibili.com/bangumi/play/ep123/extra",
        "prefix https://www.bilibili.com/bangumi/play/ep123",
    ],
)
def test_extract_bangumi_id_rejects_untrusted_or_unsupported_urls(source):
    assert extract_bangumi_id(source) is None


class TestIsBilibiliURL:
    def test_bv_url(self):
        assert is_bilibili_url("https://www.bilibili.com/video/BV1GJ411x7h7") is True

    def test_raw_bv(self):
        assert is_bilibili_url("BV1GJ411x7h7") is True

    def test_short_link(self):
        assert is_bilibili_url("https://b23.tv/abc123") is True

    def test_embedded_short_link_is_rejected(self):
        assert is_bilibili_url(
            "https://example.com/?next=https://b23.tv/abc123"
        ) is False

    def test_non_bilibili(self):
        assert is_bilibili_url("https://youtube.com/watch?v=abc") is False

    def test_http_url_is_rejected(self):
        assert is_bilibili_url(
            "http://www.bilibili.com/video/BV1GJ411x7h7"
        ) is False


class TestSanitizeFilename:
    def test_basic(self):
        assert sanitize_filename("Hello World") == "Hello World"

    def test_invalid_chars(self):
        assert sanitize_filename('file:name.txt') == "file_name.txt"
        assert sanitize_filename('path/to/file') == "path_to_file"

    def test_control_chars(self):
        result = sanitize_filename("hello\x00world")
        assert "\x00" not in result

    def test_too_long(self):
        name = "a" * 300
        result = sanitize_filename(name)
        assert len(result) <= 200

    def test_cjk_name_is_limited_by_encoded_size(self):
        result = sanitize_filename("番" * 200)

        assert len(result.encode("utf-8")) <= 200

    def test_empty_after_clean(self):
        assert sanitize_filename("   ") == "untitled"

    def test_windows_reserved_names(self):
        """Windows reserved device names should be prefixed with underscore."""
        assert sanitize_filename("CON") == "_CON"
        assert sanitize_filename("PRN") == "_PRN"
        assert sanitize_filename("NUL") == "_NUL"
        assert sanitize_filename("AUX") == "_AUX"
        assert sanitize_filename("COM1") == "_COM1"
        assert sanitize_filename("LPT9") == "_LPT9"
        assert sanitize_filename("con.txt") == "_con.txt"
        # Normal names should pass through
        assert sanitize_filename("Content") == "Content"
        assert sanitize_filename("Contact") == "Contact"


@pytest.mark.parametrize(
    "url",
    [
        "http://i0.hdslb.com/file.json",
        "https://user:pass@i0.hdslb.com/file.json",
        "https://hdslb.com.example.org/file.json",
        "https://example.org/file.json",
        "https://i0.hdslb.com:8443/file.json",
    ],
)
def test_trusted_https_url_rejects_unsafe_destinations(url):
    with pytest.raises(ValueError):
        trusted_https_url(url, BILIBILI_RESOURCE_HOSTS)


def test_trusted_https_url_accepts_protocol_relative_resource_url():
    assert trusted_https_url(
        "//i0.hdslb.com/file.json", BILIBILI_RESOURCE_HOSTS
    ) == "https://i0.hdslb.com/file.json"


def test_trusted_https_url_can_upgrade_trusted_http_resource():
    assert trusted_https_url(
        "http://i1.hdslb.com/file.jpg",
        BILIBILI_RESOURCE_HOSTS,
        upgrade_http=True,
    ) == "https://i1.hdslb.com/file.jpg"

    with pytest.raises(ValueError):
        trusted_https_url(
            "http://example.org/file.jpg",
            BILIBILI_RESOURCE_HOSTS,
            upgrade_http=True,
        )


def test_trusted_https_url_accepts_bilibili_partner_edge_domain():
    url = "https://node.edge.mountaintoys.cn/video.m4s"
    assert trusted_https_url(url, BILIBILI_RESOURCE_HOSTS) == url


def test_trusted_https_url_does_not_trust_partner_parent_domain():
    with pytest.raises(ValueError):
        trusted_https_url(
            "https://mountaintoys.cn/video.m4s", BILIBILI_RESOURCE_HOSTS
        )


def test_smtcdn_media_zone_is_trusted_without_trusting_parent_or_suffix_tricks():
    url = "https://6cd5024e4e589521b85d1e73f3f94e4e.v.smtcdns.net/segment.m4s"
    assert trusted_https_url(url, BILIBILI_RESOURCE_HOSTS) == url
    for url in (
        "https://other.smtcdns.net/segment.m4s",
        "https://v.smtcdns.net.evil.test/segment.m4s",
    ):
        with pytest.raises(ValueError):
            trusted_https_url(url, BILIBILI_RESOURCE_HOSTS)


@pytest.mark.parametrize("port", ["", ":443"])
def test_trusted_https_url_accepts_bilibili_akamai_media_host(port):
    url = f"https://upos-hz-mirrorakam.akamaized.net{port}/video.m4s?token=test%2Fsignature"
    assert trusted_https_url(url, BILIBILI_RESOURCE_HOSTS) == url


@pytest.mark.parametrize(
    "url",
    [
        "https://akamaized.net/video.m4s",
        "https://other.akamaized.net/video.m4s",
        "https://upos-hz-mirrorakam.akamaized.net.evil.test/video.m4s",
        "https://fake-upos-hz-mirrorakam.akamaized.net/video.m4s",
        "http://upos-hz-mirrorakam.akamaized.net/video.m4s",
        "https://upos-hz-mirrorakam.akamaized.net:8443/video.m4s",
        "https://user:pass@upos-hz-mirrorakam.akamaized.net/video.m4s",
    ],
)
def test_trusted_https_url_keeps_akamai_media_host_boundary(url):
    with pytest.raises(ValueError):
        trusted_https_url(url, BILIBILI_RESOURCE_HOSTS)


@pytest.mark.parametrize("authority", [
    "bilivideo.cn:8082", "mcdn.bilivideo.cn:8082",
    "edge.mountaintoys.cn:4483", "cdn.edge.mountaintoys.cn:4483",
])
def test_extra_cdn_ports_are_media_only(authority):
    url = f"https://{authority}/video.m4s"
    assert trusted_media_url(url) == url
    assert trusted_media_url("//" + authority + "/video.m4s") == url
    assert trusted_media_url("audio.m4s", base=url) == f"https://{authority}/audio.m4s"
    with pytest.raises(UntrustedResourceURLError):
        trusted_https_url(url, BILIBILI_RESOURCE_HOSTS)


@pytest.mark.parametrize("url", [
    "https://bilivideo.cn:4483/v",
    "https://edge.mountaintoys.cn:8082/v",
    "https://mountaintoys.cn:4483/v",
    "https://hdslb.com:8082/v",
    "https://bilivideo.com:8082/v",
    "https://bilivideo.cn:8443/v",
    "https://notbilivideo.cn:8082/v",
    "https://bilivideo.cn.example.org:8082/v",
    "https://bilivideo.cn:65536/v",
    "https://bilivideo.cn:bad/v",
    "https://[bad",
    "https://user:pass@bilivideo.cn:8082/v",
    "https://@bilivideo.cn:8082/v",
    "http://bilivideo.cn:8082/v",
])
def test_media_rejects_invalid_candidates_and_redirects(url):
    with pytest.raises(MediaAddressError):
        trusted_media_url(url)
    with pytest.raises(MediaAddressError):
        trusted_media_url(url, base="https://a.bilivideo.cn:8082/v")


def test_media_redirect_checks_destination_port_independently():
    base = "https://a.bilivideo.cn:8082/v"
    target = "https://b.edge.mountaintoys.cn:4483/v"
    assert trusted_media_url(target, base=base) == target
    for url in ("https://a.bilivideo.com/v", "https://a.bilivideo.com:443/v"):
        assert trusted_media_url(url, base=target) == url
