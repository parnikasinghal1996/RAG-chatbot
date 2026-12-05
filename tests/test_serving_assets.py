"""Phase 8: the pinned serving assets and the script that fetches them.

The script is the Vercel build command, so what it must never do is keep a file that is not the
pinned one. These tests run it against a small HTTP server on this machine: a good download, one
that is already there, a corrupt file, wrong bytes, a short body, a transient failure, a redirect,
no server at all, and ``--check``, which uses no network."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from config.settings import PROJECT_ROOT
from tests.serving import free_port

_spec = importlib.util.spec_from_file_location(
    "fetch_serving_assets_script", PROJECT_ROOT / "scripts" / "fetch_serving_assets.py"
)
script = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = script
_spec.loader.exec_module(script)

REPO = "example/model"
REVISION = "a" * 40
MODEL = b"pretend this is an onnx graph" * 100
TOKENIZER = b'{"pretend": "tokenizer"}'
Reply = tuple[int, bytes, dict[str, str]]


class Server:
    """A server on this machine; ``reply(path)`` decides what each request gets."""

    def __init__(self, reply: Callable[[str, int], Reply]) -> None:
        self.paths: list[str] = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - the name http.server looks for
                owner.paths.append(self.path)
                status, body, headers = reply(self.path, len(owner.paths))
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                return None

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_port}"

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def spec(remote: str, local: str, body: bytes) -> dict:
    return {
        "remote": remote,
        "local": local,
        "size": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }


@pytest.fixture
def assets(tmp_path):
    path = tmp_path / "assets.json"
    path.write_text(
        json.dumps(
            {
                "repo": REPO,
                "revision": REVISION,
                "files": [
                    spec("onnx/model.onnx", "model.onnx", MODEL),
                    spec("tokenizer.json", "tokenizer.json", TOKENIZER),
                ],
            }
        ),
        encoding="utf-8",
    )
    return path


BODIES = {
    f"/{REPO}/resolve/{REVISION}/onnx/model.onnx": MODEL,
    f"/{REPO}/resolve/{REVISION}/tokenizer.json": TOKENIZER,
}


def good(path: str, count: int) -> Reply:
    return (200, BODIES[path], {}) if path in BODIES else (404, b"", {})


@pytest.fixture
def serve(monkeypatch):
    started: list[Server] = []
    monkeypatch.setattr(script, "time", SimpleNamespace(sleep=lambda seconds: None))  # no waiting

    def start(reply: Callable[[str, int], Reply] = good) -> Server:
        server = Server(reply)
        started.append(server)
        monkeypatch.setenv("SERVING_ASSETS_BASE_URL", server.url)
        return server

    yield start
    for server in started:
        server.close()


def run(assets, dest, *extra: str) -> int:
    return script.main(["--assets", str(assets), "--dest", str(dest), *extra])


# --- the list itself ---------------------------------------------------------------------------


def test_the_pinned_list_is_well_formed():
    data = json.loads((PROJECT_ROOT / "serving" / "assets.json").read_text(encoding="utf-8"))
    assert data["repo"] == "sentence-transformers/all-MiniLM-L6-v2"
    assert re.fullmatch(r"[0-9a-f]{40}", data["revision"])  # a commit, never "main"
    by_local = {f["local"]: f for f in data["files"]}
    assert set(by_local) == {"model.onnx", "tokenizer.json"}
    for f in data["files"]:
        assert re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) and f["size"] > 0
    script.load_assets(PROJECT_ROOT / "serving" / "assets.json")  # and it passes its own checks


@pytest.mark.parametrize("bad", ["../escape.onnx", "/etc/passwd", "a/../../b"])
def test_a_path_that_leaves_the_folder_is_refused(tmp_path, capsys, bad):
    path = tmp_path / "assets.json"
    path.write_text(
        json.dumps(
            {
                "repo": REPO,
                "revision": REVISION,
                "files": [{"remote": "x", "local": bad, "size": 1, "sha256": "0" * 64}],
            }
        ),
        encoding="utf-8",
    )
    assert run(path, tmp_path / "model") == 1
    assert "relative path" in capsys.readouterr().err


def test_the_url_names_the_pinned_revision_and_the_base_can_be_replaced(monkeypatch):
    assets = {"repo": REPO, "revision": REVISION}
    one = {"remote": "onnx/model.onnx"}
    monkeypatch.delenv("SERVING_ASSETS_BASE_URL", raising=False)
    assert script.url_for(assets, one) == (
        f"https://huggingface.co/{REPO}/resolve/{REVISION}/onnx/model.onnx"
    )
    monkeypatch.setenv("SERVING_ASSETS_BASE_URL", "http://mirror.test/")
    assert (
        script.url_for(assets, one)
        == f"http://mirror.test/{REPO}/resolve/{REVISION}/onnx/model.onnx"
    )


# --- downloading -------------------------------------------------------------------------------


def test_the_files_are_fetched_checked_and_kept(assets, tmp_path, serve, capsys):
    server = serve()
    dest = tmp_path / "model"
    assert run(assets, dest) == 0
    assert (dest / "model.onnx").read_bytes() == MODEL
    assert (dest / "tokenizer.json").read_bytes() == TOKENIZER
    assert sorted(path.name for path in dest.iterdir()) == ["model.onnx", "tokenizer.json"]
    assert sorted(server.paths) == sorted(BODIES)
    lines = capsys.readouterr().out.splitlines()
    assert sum(line.startswith("fetched") for line in lines) == 2


def test_a_file_that_is_there_and_right_is_not_fetched_again(assets, tmp_path, serve, capsys):
    server = serve()
    dest = tmp_path / "model"
    run(assets, dest)
    capsys.readouterr()
    before = len(server.paths)
    assert run(assets, dest) == 0
    assert len(server.paths) == before  # nothing was asked for
    lines = capsys.readouterr().out.splitlines()
    assert sum(line.startswith("ok ") for line in lines) == 2


def test_a_corrupt_file_is_replaced(assets, tmp_path, serve):
    serve()
    dest = tmp_path / "model"
    run(assets, dest)
    (dest / "model.onnx").write_bytes(MODEL[:-1] + b"X")  # the right size, the wrong bytes
    assert run(assets, dest) == 0
    assert (dest / "model.onnx").read_bytes() == MODEL


def test_bytes_that_are_not_the_pinned_ones_are_refused_and_nothing_is_kept(
    assets, tmp_path, serve, capsys
):
    def wrong(path: str, count: int) -> Reply:
        return (200, b"X" * len(BODIES[path]), {}) if path in BODIES else (404, b"", {})

    server = serve(wrong)
    dest = tmp_path / "model"
    assert run(assets, dest) == 1
    assert list(dest.glob("*")) == []  # no file, and no half-written ".part"
    assert (
        len(server.paths) == 2 * script.ATTEMPTS
    )  # each file was tried the allowed number of times
    err = capsys.readouterr().err
    assert "expected" in err and "2 file(s) not available" in err


def test_a_list_whose_size_contradicts_its_hash_is_refused(tmp_path, serve, capsys):
    # the bytes are the ones the hash names, but the list says another size: one of them is wrong
    path = tmp_path / "assets.json"
    wrong = {**spec("tokenizer.json", "tokenizer.json", TOKENIZER), "size": len(TOKENIZER) + 1}
    path.write_text(
        json.dumps({"repo": REPO, "revision": REVISION, "files": [wrong]}), encoding="utf-8"
    )
    serve()
    assert run(path, tmp_path / "model") == 1
    assert not (tmp_path / "model" / "tokenizer.json").exists()


def test_a_body_that_is_too_short_is_refused(assets, tmp_path, serve):
    def short(path: str, count: int) -> Reply:
        return (200, BODIES[path][:-5], {}) if path in BODIES else (404, b"", {})

    serve(short)
    dest = tmp_path / "model"
    assert run(assets, dest) == 1
    assert list(dest.glob("*")) == []


def test_a_failure_that_passes_is_retried(assets, tmp_path, serve):
    def flaky(path: str, count: int) -> Reply:
        return (503, b"busy", {}) if count == 1 else good(path, count)

    server = serve(flaky)
    assert run(assets, tmp_path / "model") == 0
    assert len(server.paths) == 3  # the first request failed, and was made again


def test_a_redirect_is_followed(assets, tmp_path, serve):
    def redirect(path: str, count: int) -> Reply:
        if path in BODIES:
            return (302, b"", {"Location": "/cdn" + path})
        if path.startswith("/cdn/") and path[4:] in BODIES:
            return (200, BODIES[path[4:]], {})
        return (404, b"", {})

    serve(redirect)
    dest = tmp_path / "model"
    assert run(assets, dest) == 0 and (dest / "model.onnx").read_bytes() == MODEL


def test_no_server_is_an_error_that_names_the_way_out(assets, tmp_path, serve, monkeypatch, capsys):
    serve()
    monkeypatch.setenv("SERVING_ASSETS_BASE_URL", f"http://127.0.0.1:{free_port()}")
    assert run(assets, tmp_path / "model") == 1
    err = capsys.readouterr().err
    assert "could not fetch" in err and "SERVING_ASSETS_BASE_URL" in err


# --- --check -------------------------------------------------------------------------------------


def test_check_uses_no_network_and_passes_on_the_right_files(assets, tmp_path, serve, monkeypatch):
    serve()
    dest = tmp_path / "model"
    run(assets, dest)
    monkeypatch.setenv("SERVING_ASSETS_BASE_URL", f"http://127.0.0.1:{free_port()}")  # unreachable
    assert run(assets, dest, "--check") == 0


def test_check_fails_on_a_missing_or_wrong_file_and_downloads_nothing(assets, tmp_path, capsys):
    dest = tmp_path / "model"
    assert run(assets, dest, "--check") == 1
    assert not dest.exists() or list(dest.glob("*")) == []
    dest.mkdir()
    (dest / "model.onnx").write_bytes(b"not the file")
    assert run(assets, dest, "--check") == 1
    assert "MISSING" in capsys.readouterr().err


def test_the_files_in_this_checkout_are_the_pinned_ones():
    folder = PROJECT_ROOT / "serving" / "model"
    if not (folder / "model.onnx").exists():
        pytest.skip("serving/model is not fetched here: python scripts/fetch_serving_assets.py")
    assert script.main(["--check"]) == 0
