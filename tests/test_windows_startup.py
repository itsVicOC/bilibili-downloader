"""Startup resources and background initialization, without network requests."""

from concurrent.futures import ThreadPoolExecutor

from PySide6.QtGui import QImage

from bilibili_downloader.api.client import BilibiliAPIClient
from bilibili_downloader.gui import first_frame
from bilibili_downloader.gui.widgets.workspace_background import background_file_key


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


def test_initial_background_read_and_invalid_files(tmp_path):
    path = tmp_path / "background.png"
    image = QImage(64, 48, QImage.Format_RGB32)
    image.fill(0xffabcdef)
    assert image.save(str(path))
    key = background_file_key(path)
    assert first_frame._decode(key) == image
    path.write_bytes(b"invalid")
    assert first_frame._decode(key) is None
    assert first_frame._decode(background_file_key(path)) is None
    path.unlink()
    assert first_frame._decode(key) is None


def test_initial_background_rejects_oversize_image(tmp_path):
    path = tmp_path / "wide.png"
    image = QImage(3841, 16, QImage.Format_RGB32)
    image.fill(0)
    assert image.save(str(path))
    assert first_frame._decode(background_file_key(path)) is None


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


def test_first_frame_cancellation_is_per_window():
    first = first_frame.FirstFrame()
    second = first_frame.FirstFrame()
    assert first.shutdown_ready()
    assert first._cancelled.is_set()
    assert not second._cancelled.is_set()
    assert second.shutdown_ready()
