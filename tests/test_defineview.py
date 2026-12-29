"""
defineview: renders a define.xml, writes the HTML beside it (or to the temp folder) and opens it in the browser. The
in-process tests record what would be opened rather than starting a browser; the CLI tests always pass --no-open, and
check exit codes and files only, since the windowed Windows build may have no stdout or stderr.
"""
import hashlib
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

import pytest

from defineutils import __version__
from defineutils.definehtml import DefineHtml, DefineHtmlWriteError
from defineutils.defineview import DefineViewer, DefineViewError, delete_old_temp_pages, open_in_browser
from defineutils.defineview import __main__ as defineview_cli
from defineutils.defineview import defineview as defineview_module

DATA = Path(__file__).parent


@pytest.fixture
def define_copy(tmp_path: Path) -> Path:
    """a copy of tests/define.xml, alone in its folder"""
    (tmp_path / "study").mkdir()
    define = tmp_path / "study" / "study.xml"
    shutil.copy(DATA / "define.xml", define)
    return define


@pytest.fixture
def temp(tmp_path: Path, monkeypatch) -> Path:
    """the temp folder defineview writes to, in place of the real one"""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


@pytest.fixture
def opened(monkeypatch) -> list:
    """the pages defineview opens, recorded instead of opened"""
    pages = []
    monkeypatch.setattr(defineview_cli, "open_in_browser", pages.append)
    return pages


def _main(monkeypatch, *args: str) -> int:
    monkeypatch.setattr(sys, "argv", ["defineview", *args])
    return defineview_cli.main()


def _relative_html(define: Path, tmp_path: Path) -> bytes:
    """the HTML definehtml writes for define, with its links relative"""
    out_file = tmp_path / "reference.html"
    DefineHtml(define).transform_to_html_file(out_file)
    return out_file.read_bytes()


def _without_marker(page: Path) -> bytes:
    """the page defineview wrote, without its last line, the marker, which must match the rest"""
    content = page.read_bytes()
    html = content[:-defineview_module.MARKER_LENGTH]
    assert content[len(html):].decode() == defineview_module.MARKER.format(hashlib.sha256(html).hexdigest())
    return html


def _only_file(folder: Path) -> Path:
    files = [path for path in folder.rglob("*") if path.is_file()]
    assert len(files) == 1, files
    return files[0]


# where the HTML goes

def test_opens_the_html_written_beside_the_define(define_copy, temp, opened, tmp_path, monkeypatch):
    assert _main(monkeypatch, str(define_copy)) == 0

    html_file = define_copy.with_suffix(".html")
    assert opened == [html_file]
    assert _without_marker(html_file) == _relative_html(define_copy, tmp_path)
    assert not list(temp.iterdir())
    assert sorted(path.name for path in define_copy.parent.iterdir()) == ["study.html", "study.xml"]


def test_replaces_its_own_page_beside_the_define(define_copy, temp, opened, monkeypatch):
    html_file = define_copy.with_suffix(".html")
    assert _main(monkeypatch, str(define_copy)) == 0
    define_copy.write_text(define_copy.read_text(encoding="utf-8").replace("<StudyName>", "<StudyName>Renamed "),
                           encoding="utf-8")

    assert _main(monkeypatch, str(define_copy)) == 0

    assert opened == [html_file, html_file]
    assert b"Renamed " in _without_marker(html_file)


def _someone_elses(define: Path) -> None:
    define.with_suffix(".html").write_text("the sponsor's page", encoding="utf-8")


def _definehtmls(define: Path) -> None:
    DefineHtml(define, comments_table=True).transform_to_html_file(define.with_suffix(".html"))


def _edited(define: Path) -> None:
    page = DefineViewer(define).write_html()
    page.write_bytes(page.read_bytes().replace(b"<body", b"<!-- my notes --><body"))


def _empty(define: Path) -> None:
    define.with_suffix(".html").touch()


@pytest.mark.parametrize("make", [_someone_elses, _definehtmls, _edited, _empty])
def test_leaves_a_page_it_did_not_write_alone(make, define_copy, temp, opened, monkeypatch, capsys):
    make(define_copy)
    before = define_copy.with_suffix(".html").read_bytes()

    assert _main(monkeypatch, str(define_copy)) == 0

    assert define_copy.with_suffix(".html").read_bytes() == before
    html_file = _only_file(temp)
    assert opened == [html_file]
    assert f'href="{define_copy.parent.as_uri()}/acrf.pdf#page=' in html_file.read_text(encoding="utf-8")
    assert str(html_file) in capsys.readouterr().err


def test_a_write_that_fails_part_way_keeps_the_page_there(define_copy, temp, monkeypatch):
    html_file = DefineViewer(define_copy).write_html()
    before = html_file.read_bytes()
    real_open = open

    class FullDisk:
        def __init__(self, file):
            self.file = file

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.file.close()

        def write(self, content):
            self.file.write(content[:100])
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(defineview_module, "open", lambda file, mode: FullDisk(real_open(file, mode)), raising=False)

    with pytest.raises(DefineHtmlWriteError, match="No space left"):
        DefineViewer(define_copy, out_file=html_file).write_html()

    assert html_file.read_bytes() == before
    assert sorted(path.name for path in define_copy.parent.iterdir()) == ["study.html", "study.xml"]


def test_the_define_itself_is_never_replaced(tmp_path, temp, opened, monkeypatch):
    # a define.xml named .html: its page's place is its own
    define = tmp_path / "study.html"
    shutil.copy(DATA / "define.xml", define)
    before = define.read_bytes()

    assert _main(monkeypatch, str(define)) == 0
    assert _main(monkeypatch, "-o", str(define), str(define)) == 2

    assert define.read_bytes() == before


def test_temp_writes_to_the_temp_folder_with_absolute_links(define_copy, temp, opened, monkeypatch):
    assert _main(monkeypatch, "--temp", str(define_copy)) == 0

    html_file = _only_file(temp)
    assert opened == [html_file]
    assert html_file == DefineViewer(define_copy).temp_folder / "study.html"
    assert f'href="{define_copy.parent.as_uri()}/acrf.pdf#page=' in html_file.read_text(encoding="utf-8")
    assert not define_copy.with_suffix(".html").exists()


def test_falls_back_to_temp_when_the_define_folder_cant_be_written(define_copy, temp, opened, monkeypatch):
    real_open = open

    def no_writing_beside_the_define(file, *args, **kwargs):
        if Path(file).parent == define_copy.parent and "b" in args[0] and "x" in args[0]:
            raise PermissionError(13, "Permission denied", str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(defineview_module, "open", no_writing_beside_the_define, raising=False)

    assert _main(monkeypatch, str(define_copy)) == 0

    html_file = _only_file(temp)
    assert opened == [html_file]
    assert f'href="{define_copy.parent.as_uri()}/acrf.pdf#page=' in html_file.read_text(encoding="utf-8")
    assert not define_copy.with_suffix(".html").exists()


def test_out_file_in_another_folder_gets_absolute_links(define_copy, temp, opened, tmp_path, monkeypatch):
    out_file = tmp_path / "view.html"

    assert _main(monkeypatch, "-o", str(out_file), str(define_copy)) == 0

    assert opened == [out_file]
    assert f'href="{define_copy.parent.as_uri()}/acrf.pdf#page=' in out_file.read_text(encoding="utf-8")


def test_out_file_beside_the_define_keeps_relative_links(define_copy, temp, opened, tmp_path, monkeypatch):
    out_file = define_copy.parent / "view.html"

    assert _main(monkeypatch, "--no-open", "-o", str(out_file), str(define_copy)) == 0

    assert opened == []
    assert _without_marker(out_file) == _relative_html(define_copy, tmp_path)


def test_each_define_has_its_own_temp_folder(define_copy, temp):
    other = define_copy.parent.parent / "other" / define_copy.name

    folder = DefineViewer(define_copy).temp_folder

    assert folder.parent == defineview_module.temp_root()
    assert folder.parent.parent == temp and folder.parent.name.startswith("defineutils")
    assert folder == DefineViewer(define_copy.parent / ".." / "study" / define_copy.name).temp_folder
    assert folder != DefineViewer(other).temp_folder


def test_temp_and_an_out_file_cant_be_combined(define_copy, tmp_path):
    with pytest.raises(DefineViewError, match="not both"):
        DefineViewer(define_copy, temp=True, out_file=tmp_path / "view.html")


# several define.xml files, as when they are dropped on defineview

def test_each_define_is_opened(define_copy, temp, opened, monkeypatch):
    other = define_copy.with_name("other.xml")
    shutil.copy(define_copy, other)

    assert _main(monkeypatch, str(define_copy), str(other)) == 0

    assert opened == [define_copy.with_suffix(".html"), other.with_suffix(".html")]


def test_a_define_that_cant_be_shown_does_not_stop_the_others(define_copy, temp, opened, monkeypatch):
    assert _main(monkeypatch, str(define_copy.with_name("missing.xml")), str(define_copy)) == 2

    assert [page.name for page in opened] == ["missing.error.html", "study.html"]


@pytest.mark.parametrize("args, message", [(["-o", "x.html", "a.xml", "b.xml"], "one define.xml"),
                                           (["-o", "x.xml", "a.xml"], "must name an .html file")])
def test_an_out_file_that_cant_be_used_is_a_usage_error(args, message, monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        _main(monkeypatch, *args)

    assert excinfo.value.code == 2
    assert message in capsys.readouterr().err


# temp copies are deleted once they are old

def _aged(folder: Path, days: float) -> Path:
    when = time.time() - days * 24 * 60 * 60
    for path in [*folder.iterdir(), folder]:
        os.utime(path, (when, when))
    return folder


def _temp_copy(define: Path, name: str) -> Path:
    copy = define.with_name(name)
    shutil.copy(define, copy)
    return DefineViewer(copy, temp=True).write_html().parent


def test_old_temp_copies_are_deleted(define_copy, temp, opened, monkeypatch):
    old = _aged(_temp_copy(define_copy, "old.xml"), 8)
    recent = _aged(_temp_copy(define_copy, "recent.xml"), 6)

    assert _main(monkeypatch, str(define_copy)) == 0

    assert not old.exists()
    assert (recent / "recent.html").exists()


def test_only_defineviews_own_temp_folders_are_deleted(define_copy, temp):
    with_another_file = _temp_copy(define_copy, "a.xml")
    (with_another_file / "notes.txt").write_text("keep me", encoding="utf-8")
    another_name = defineview_module.temp_root() / "my pages"
    another_name.mkdir()
    (another_name / "page.html").write_text("keep me", encoding="utf-8")
    for folder in (with_another_file, another_name):
        _aged(folder, 30)

    delete_old_temp_pages()

    assert len(list(with_another_file.iterdir())) == 2
    assert (another_name / "page.html").exists()


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="the temp folder is only shared on macOS and Linux")
def test_a_temp_root_that_is_a_symlink_is_refused(define_copy, temp, tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    defineview_module.temp_root().symlink_to(elsewhere)

    with pytest.raises(DefineHtmlWriteError, match="belongs to you"):
        DefineViewer(define_copy, temp=True).write_html()

    assert not list(elsewhere.iterdir())


# a define.xml that can't be shown opens a page saying why

def _not_well_formed(folder: Path) -> Path:
    path = folder / "broken.xml"
    path.write_text("<ODM><broken></ODM>", encoding="utf-8")
    return path


def _not_define_xml(folder: Path) -> Path:
    path = folder / "schema.xml"
    shutil.copy(DATA.parent / "defineutils" / "validate" / "schema" / "cdisc-define-2.1" / "define2-1-0.xsd", path)
    return path


@pytest.mark.parametrize("make, reason", [(lambda folder: folder / "missing.xml", "not found"),
                                          (_not_well_formed, "not well-formed XML"),
                                          (_not_define_xml, "not a Define-XML v2.1 document")],
                         ids=["missing", "not well-formed", "not Define-XML"])
def test_a_define_that_cant_be_shown_opens_an_error_page(make, reason, tmp_path, temp, opened, monkeypatch, capsys):
    (tmp_path / "study").mkdir()
    define = make(tmp_path / "study")

    assert _main(monkeypatch, str(define)) == 2

    page = DefineViewer(define).temp_folder / f"{define.stem}.error.html"
    assert opened == [page]
    text = page.read_text(encoding="utf-8")
    assert f"{define.name} could not be shown" in text
    assert reason in text
    assert reason in capsys.readouterr().err
    # nothing is written beside the define.xml, and the plain-XML link is offered when there is a file to show
    assert sorted(path.name for path in define.parent.iterdir()) == ([define.name] if define.exists() else [])
    assert (f'href="{define.as_uri()}"' in text) == define.exists()


@pytest.mark.parametrize("path", [".", ""])
def test_a_folder_is_reported_as_a_folder(path, tmp_path, temp, opened, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert _main(monkeypatch, path) == 2

    assert "is a folder" in opened[0].read_text(encoding="utf-8")


@pytest.mark.skipif(sys.platform in ("win32", "darwin"), reason="file names are always Unicode there")
def test_a_file_name_that_is_not_unicode_gets_a_page(tmp_path, temp, opened, monkeypatch):
    define = tmp_path / os.fsdecode(b"caf\xe9.xml")
    shutil.copy(DATA / "define.xml", define)

    assert _main(monkeypatch, str(define)) == 2

    assert "not valid Unicode" in opened[0].read_text(encoding="utf-8")


def test_without_a_temp_folder_the_problem_is_still_reported(tmp_path, opened, monkeypatch, capsys):
    def no_temp_folder():
        raise FileNotFoundError(2, "No usable temporary directory found")

    monkeypatch.setattr(tempfile, "gettempdir", no_temp_folder)

    assert _main(monkeypatch, str(tmp_path / "missing.xml")) == 2

    err = capsys.readouterr().err
    assert "not found" in err and "No usable temporary directory" in err


def test_an_unexpected_error_opening_the_page_is_reported(define_copy, temp, monkeypatch, capsys):
    def crash(page):
        raise RuntimeError("simulated defect")

    monkeypatch.setattr(defineview_cli, "open_in_browser", crash)

    assert _main(monkeypatch, str(define_copy)) == 1

    assert "RuntimeError: simulated defect" in capsys.readouterr().err


def test_the_error_page_escapes_the_message(define_copy, temp):
    page = DefineViewer(define_copy).write_error_page("<script>alert(1)</script> & more")

    text = page.read_text(encoding="utf-8")
    assert "&lt;script&gt;alert(1)&lt;/script&gt; &amp; more" in text
    assert "<script>" not in text


def test_an_unexpected_error_opens_a_page_with_the_traceback(define_copy, temp, opened, monkeypatch, capsys):
    def crash(self):
        raise RuntimeError("simulated defect")

    monkeypatch.setattr(DefineViewer, "write_html", crash)

    assert _main(monkeypatch, str(define_copy)) == 1

    text = opened[0].read_text(encoding="utf-8")
    assert "failed unexpectedly" in text
    assert "RuntimeError: simulated defect" in text
    assert defineview_module.ISSUES in text
    assert "Traceback" in capsys.readouterr().err


def test_a_browser_that_wont_start_is_reported(define_copy, temp, monkeypatch, capsys):
    def no_browser(page):
        raise DefineViewError(f"No browser could be started to show {page}.")

    monkeypatch.setattr(defineview_cli, "open_in_browser", no_browser)

    assert _main(monkeypatch, str(define_copy)) == 2

    assert "No browser could be started" in capsys.readouterr().err


def test_an_error_page_that_cant_be_written_is_reported(tmp_path, opened, monkeypatch, capsys):
    # the temp folder is a file, so no folder can be made in it
    not_a_folder = tmp_path / "temp"
    not_a_folder.write_text("", encoding="utf-8")
    monkeypatch.setattr(tempfile, "tempdir", str(not_a_folder))

    assert _main(monkeypatch, str(tmp_path / "missing.xml")) == 2

    assert opened == []
    err = capsys.readouterr().err
    assert "not found" in err
    assert "Unable to write" in err


# without a console, as on Windows, messages go to a message box

@pytest.fixture
def message_boxes(monkeypatch) -> list:
    """the messages shown in a message box, as on Windows, recorded with whether each is an error"""
    shown = []
    monkeypatch.setattr(defineview_cli, "WINDOWS", True)
    monkeypatch.setattr(defineview_cli, "_message_box", lambda message, error: shown.append((message, error)))
    return shown


def _without_a_console(monkeypatch) -> None:
    """
    no stdout or stderr, as for the windowed Windows build. Called in the test itself: pytest's output capturing sets
    both again once the fixtures are set up
    """
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)


@pytest.mark.parametrize("args, code, message", [(["--version"], 0, f"defineview {__version__}"),
                                                 ([], 2, "Right-click the define.xml"),
                                                 (["--temp", "-o", "x.html", "x.xml"], 2, "not allowed with")],
                         ids=["version", "no define", "usage error"])
def test_without_a_console_argparse_output_goes_to_a_message_box(message_boxes, monkeypatch, args, code, message):
    _without_a_console(monkeypatch)

    with pytest.raises(SystemExit) as excinfo:
        _main(monkeypatch, *args)

    assert excinfo.value.code == code
    assert len(message_boxes) == 1
    assert message in message_boxes[0][0]
    # only the usage error is shown as an error
    assert message_boxes[0][1] == ("-o" in args)


def test_without_a_console_a_problem_with_no_page_goes_to_a_message_box(message_boxes, tmp_path, opened,
                                                                         monkeypatch):
    not_a_folder = tmp_path / "temp"
    not_a_folder.write_text("", encoding="utf-8")
    monkeypatch.setattr(tempfile, "tempdir", str(not_a_folder))
    _without_a_console(monkeypatch)

    assert _main(monkeypatch, str(tmp_path / "missing.xml")) == 2

    assert len(message_boxes) == 1
    assert "not found" in message_boxes[0][0]
    assert "Unable to write" in message_boxes[0][0]


def test_without_a_console_a_shown_page_needs_no_message_box(message_boxes, define_copy, temp, opened, monkeypatch):
    _without_a_console(monkeypatch)

    assert _main(monkeypatch, str(define_copy)) == 0

    assert message_boxes == []


def test_with_a_console_the_help_is_printed(monkeypatch, capsys):
    with pytest.raises(SystemExit) as excinfo:
        _main(monkeypatch)

    assert excinfo.value.code == 2
    assert capsys.readouterr().out.startswith("usage: defineview ")


# opening the page

def test_open_in_browser_opens_the_page_as_a_file_url(tmp_path, monkeypatch):
    urls = []
    monkeypatch.setattr(defineview_module.webbrowser, "open", lambda url: urls.append(url) or True)

    open_in_browser(tmp_path / "study.html")

    assert urls == [(tmp_path / "study.html").as_uri()]


def test_open_in_browser_reports_a_browser_that_wont_start(tmp_path, monkeypatch):
    monkeypatch.setattr(defineview_module.webbrowser, "open", lambda url: False)

    with pytest.raises(DefineViewError, match="No browser could be started"):
        open_in_browser(tmp_path / "study.html")


def _windows(monkeypatch, startfile) -> list:
    """open_in_browser as on Windows, with os.startfile replaced; returns the URLs given to webbrowser"""
    urls = []
    monkeypatch.setattr(defineview_module, "WINDOWS", True)
    monkeypatch.setattr(defineview_module.os, "startfile", startfile, raising=False)
    monkeypatch.setattr(defineview_module.webbrowser, "open", lambda url: urls.append(url) or True)
    return urls


def test_on_windows_the_path_is_opened_rather_than_its_url(tmp_path, monkeypatch):
    # Windows misreads the %xx of a URL with accented or non-Latin characters
    started = []
    urls = _windows(monkeypatch, started.append)
    page = tmp_path / "José 日本語" / "study.html"

    open_in_browser(page)

    assert started == [page]
    assert urls == []


def test_on_windows_webbrowser_is_the_fallback(tmp_path, monkeypatch):
    def no_program(path):
        raise OSError(1155, "No application is associated with the specified file")

    urls = _windows(monkeypatch, no_program)

    open_in_browser(tmp_path / "study.html")

    assert urls == [(tmp_path / "study.html").as_uri()]


def test_only_an_html_page_is_opened(tmp_path, monkeypatch):
    urls = _windows(monkeypatch, lambda path: pytest.fail(f"opened {path}"))

    with pytest.raises(DefineViewError, match="not an .html file"):
        open_in_browser(tmp_path / "study.xml")

    assert urls == []


# the command, run as python -m, installed, or frozen (DEFINEUTILS_BIN); never opening a browser

@pytest.fixture
def temp_env(tmp_path: Path) -> tuple:
    """an environment whose temp folder is a new folder in tmp_path, and that folder"""
    folder = tmp_path / "temp"
    folder.mkdir()
    return {**os.environ, "TMPDIR": str(folder), "TEMP": str(folder), "TMP": str(folder)}, folder


def test_cli_writes_the_html_beside_the_define(define_copy, tmp_path, temp_env, run_cli):
    env, folder = temp_env

    completed = run_cli("defineview", "--no-open", str(define_copy), env=env)

    assert completed.returncode == 0
    assert _without_marker(define_copy.with_suffix(".html")) == _relative_html(define_copy, tmp_path)
    assert not list(folder.iterdir())


@pytest.mark.parametrize("name", ["with space", "José", "日本語", "100%", "a%20b", "a#b"])
def test_cli_path_with_special_characters(name, tmp_path, temp_env, run_cli):
    env, folder = temp_env
    define = tmp_path / name / f"{name}.xml"
    define.parent.mkdir()
    shutil.copy(DATA / "define.xml", define)

    assert run_cli("defineview", "--no-open", str(define), env=env).returncode == 0
    assert define.with_name(f"{name}.html").is_file()

    assert run_cli("defineview", "--no-open", "--temp", str(define), env=env).returncode == 0
    assert f'href="{define.parent.as_uri()}/acrf.pdf#page=' in _only_file(folder).read_text(encoding="utf-8")


def test_cli_temp_writes_to_the_temp_folder(define_copy, temp_env, run_cli):
    env, folder = temp_env

    completed = run_cli("defineview", "--no-open", "--temp", str(define_copy), env=env)

    assert completed.returncode == 0
    html_file = _only_file(folder)
    assert html_file.name == "study.html"
    assert f'href="{define_copy.parent.as_uri()}/acrf.pdf#page=' in html_file.read_text(encoding="utf-8")
    assert not define_copy.with_suffix(".html").exists()


def test_cli_writes_the_html_to_out(define_copy, tmp_path, run_cli):
    out_file = tmp_path / "view.html"

    completed = run_cli("defineview", "--no-open", "-o", str(out_file), str(define_copy))

    assert completed.returncode == 0
    assert _without_marker(out_file) == \
           DefineHtml(define_copy, absolute_links=True).transform_to_html_string().encode("utf-8")


def test_cli_missing_file_exits_2_with_an_error_page(tmp_path, temp_env, run_cli):
    env, folder = temp_env

    completed = run_cli("defineview", "--no-open", str(tmp_path / "missing.xml"), env=env)

    assert completed.returncode == 2
    page = _only_file(folder)
    assert page.name == "missing.error.html"
    assert "not found" in page.read_text(encoding="utf-8")


def test_cli_temp_and_out_exit_2(define_copy, tmp_path, run_cli):
    completed = run_cli("defineview", "--no-open", "--temp", "-o", str(tmp_path / "view.html"), str(define_copy))

    assert completed.returncode == 2
    assert not (tmp_path / "view.html").exists()
