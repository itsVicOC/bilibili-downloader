"""Startup resources and background initialization, without network requests."""

from concurrent.futures import ThreadPoolExecutor

from bilibili_downloader.api.client import BilibiliAPIClient


def test_parallel_first_use_shares_client_and_closes():
    api = BilibiliAPIClient(prepare_async=True)
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            clients = list(pool.map(lambda _: api._client, range(8)))
        assert all(client is clients[0] for client in clients)
        assert not clients[0].is_closed
    finally:
        api.close()
    assert clients[0].is_closed


def test_exit_before_first_request():
    api = BilibiliAPIClient(prepare_async=True)
    api.prepare_http()
    api.close()
    assert api._client.is_closed


def test_hidden_picker_loads_latest_background_on_show():
    from PySide6.QtWidgets import QApplication

    from bilibili_downloader.core.builtin_backgrounds import BUILTIN_BACKGROUNDS
    from bilibili_downloader.gui.widgets.background_picker import BackgroundPicker

    app = QApplication.instance() or QApplication([])
    picker = BackgroundPicker("Background")
    try:
        picker.set_reference("")
        entry = BUILTIN_BACKGROUNDS[0]
        picker.set_reference(entry.reference)
        assert picker.reset.isEnabled()
        picker.show()
        app.processEvents()
        assert picker.status.text() == entry.title
        assert not picker.preview._pixmap.isNull()
        picker.hide()
        picker.set_reference("")
        assert not picker.reset.isEnabled()
        picker.show()
        assert picker.preview._pixmap.isNull()
    finally:
        picker.close()


def test_download_context_verifies_server_identity():
    import ssl

    from bilibili_downloader.core.downloader import _create_ssl_context

    context = _create_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
    assert context.get_ca_certs()
    assert _create_ssl_context() is context


def test_unused_client_close_does_not_start_transport():
    api = BilibiliAPIClient(prepare_async=True)
    api.close()
    api.prepare_http()
    api.close()
    assert api._http is None
