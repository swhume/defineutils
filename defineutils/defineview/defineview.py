"""
Renders a define.xml with definehtml, writes the HTML and opens it in the default browser: what double-clicking a
define.xml runs once defineview has been chosen to open it.
"""
import hashlib
import html
import os
import re
import stat
import sys
import tempfile
import time
import webbrowser
from pathlib import Path

from defineutils import __version__
from defineutils.definehtml import DefineHtml, DefineHtmlWriteError

ISSUES = "https://github.com/swhume/defineutils/issues"

WINDOWS = sys.platform == "win32"

# the only files defineview writes with -o or opens; see open_in_browser()
HTML_SUFFIXES = (".html", ".htm")

# the last line of each page defineview writes: a hash of everything before it, so a page is known to be defineview's,
# and unchanged since, before it is replaced
MARKER = "<!-- written by defineview, sha256 {} -->\n"
MARKER_LENGTH = len(MARKER.format("0" * 64))

# temp copies not written again for this long are deleted, since they can hold confidential study metadata
TEMP_DAYS = 7

# the page shown instead of the HTML when the define.xml can't be shown
ERROR_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{heading}</title>
<style>
body {{ font-family: Arial, sans-serif; max-width: 60em; margin: 2em auto; padding: 0 1em; line-height: 1.5; }}
pre {{ white-space: pre-wrap; background: #f4f4f4; padding: 1em; }}
</style>
</head>
<body>
<h1>{heading}</h1>
{advice}
<pre>{message}</pre>
{link}
<p>defineview {version}</p>
</body>
</html>
"""


class DefineViewError(Exception):
    """the HTML, or the page saying why there is none, could not be written or opened"""
    pass


class DefineViewer:
    def __init__(self, define_xml_file: Path, temp: bool = False, out_file: Path = None) -> None:
        """
        :param define_xml_file: Path to the define.xml to show
        :param temp: when True, the HTML is written to temp_folder rather than beside the define.xml
        :param out_file: when given, the HTML is written there; it can't be combined with temp
        """
        if temp and out_file is not None:
            raise DefineViewError("Choose the temp folder or an output file, not both.")
        self.define = Path(define_xml_file)
        self.temp = temp
        self.out_file = None if out_file is None else Path(out_file)

    @property
    def temp_folder(self) -> Path:
        """
        this define.xml's folder in temp_root(), 12 hex digits from a hash of the define.xml's path, so each define.xml
        has its own and showing it again overwrites it
        """
        # surrogatepass: a file name that isn't valid Unicode still has a folder for its error page
        key = hashlib.sha256(_folder_key(self.define).encode("utf-8", "surrogatepass")).hexdigest()[:12]
        return temp_root() / key

    @property
    def html_beside(self) -> Path:
        """the HTML's place beside the define.xml: <name>.html"""
        return self.define.parent / f"{self.define.stem}.html"

    def write_html(self) -> Path:
        """
        renders the define.xml and writes the HTML: to out_file; with temp, to temp_folder; otherwise beside the
        define.xml as <name>.html, or to temp_folder when it can't be written there or a file that defineview didn't
        write is already there. HTML in a folder other than the define.xml's gets absolute links, so its dataset and
        document links still work
        :return: the path of the HTML
        :raises DefineHtmlGenerationError: the define.xml could not be rendered, or the HTML could not be written
        """
        if self.out_file is not None:
            return self._write(self.out_file)
        if not self.temp and _may_replace(self.html_beside):
            try:
                return self._write(self.html_beside)
            except DefineHtmlWriteError:
                # a read-only share, an email attachment's folder: the define.xml is rendered again, for the temp
                # folder, with absolute links
                pass
        try:
            folder = self._make_temp_folder()
        except OSError as e:
            raise DefineHtmlWriteError(f"Unable to create a folder in the temp folder.\n{e}") from e
        return self._write(folder / f"{self.define.stem}.html")

    def write_error_page(self, message: str, unexpected: bool = False) -> Path:
        """
        writes the page saying why the define.xml was not shown to <name>.error.html in temp_folder, never beside the
        define.xml, with a link that shows the file as plain XML in the browser when it exists
        :param message: why it was not shown: the error message, or for an unexpected error the traceback
        :param unexpected: when True, the page asks for the error to be reported
        :return: the path of the page
        :raises DefineViewError: the page could not be written
        """
        name = html.escape(self.define.name or str(self.define))
        if unexpected:
            heading = f"defineview failed unexpectedly while showing {name}"
            advice = f'<p>Please report this, with the details below, at <a href="{ISSUES}">{ISSUES}</a>.</p>'
        else:
            heading, advice = f"{name} could not be shown", ""
        try:
            exists = self.define.is_file()
        except OSError:
            exists = False
        # a link the browser follows itself: handing an .xml file to the operating system would start defineview
        # again when it is the default for .xml files
        link = (f'<p><a href="{html.escape(_absolute(self.define).as_uri())}">View {name} as plain XML</a></p>'
                if exists else "")
        page = ERROR_PAGE.format(heading=heading, advice=advice, message=html.escape(message.rstrip()), link=link,
                                 version=__version__)
        try:
            path = self._make_temp_folder() / f"{self.define.stem}.error.html"
            # backslashreplace: the message can quote a file name that isn't valid Unicode
            path.write_text(page, encoding="utf-8", errors="backslashreplace")
        except OSError as e:
            raise DefineViewError(f"Unable to write a page saying why to the temp folder.\n{e}") from e
        return path

    def _make_temp_folder(self) -> Path:
        """
        creates temp_folder
        :return: temp_folder
        :raises OSError: it could not be created, or temp_root() belongs to someone else
        """
        folder = self.temp_folder
        folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if not _is_own_folder(folder.parent):
            raise PermissionError(f"{folder.parent} is not a folder that belongs to you.")
        folder.mkdir(mode=0o700, exist_ok=True)
        return folder

    def _write(self, html_file: Path) -> Path:
        """
        renders the define.xml to html_file, with absolute links unless it is in the define.xml's folder. The page is
        written to a new file that then takes html_file's name, so a write that fails leaves the file there as it was
        """
        absolute_links = _folder_key(html_file.parent) != _folder_key(self.define.parent)
        renderer = DefineHtml(self.define, absolute_links=absolute_links)
        renderer.check_html_file(html_file)
        content = renderer.transform_to_html_string().encode("utf-8")
        content += MARKER.format(hashlib.sha256(content).hexdigest()).encode("ascii")
        # replacing a symlink itself would leave the file it points to out of date
        target = Path(os.path.realpath(html_file)) if html_file.is_symlink() else html_file
        partial = target.with_name(f"{target.name}.{os.getpid()}.tmp")
        try:
            # os.replace() would replace a read-only file on macOS and Linux
            if target.exists() and not os.access(target, os.W_OK):
                raise PermissionError(f"{target} is read-only.")
            try:
                with open(partial, "xb") as f:
                    f.write(content)
                os.replace(partial, target)
            except FileExistsError:
                raise
            except BaseException:
                partial.unlink(missing_ok=True)
                raise
        except OSError as e:
            raise DefineHtmlWriteError(f"Unable to write {html_file}.\n{e}") from e
        return html_file


def temp_root() -> Path:
    """
    the folder holding every define.xml's temp folder: <temp>/defineutils on Windows, where the temp folder is the
    user's own, and <temp>/defineutils-<user id> elsewhere, where /tmp can be shared
    """
    name = f"defineutils-{os.getuid()}" if hasattr(os, "getuid") else "defineutils"
    return Path(tempfile.gettempdir(), name)


def delete_old_temp_pages() -> None:
    """
    deletes the temp folders whose pages were all last written more than TEMP_DAYS ago. Only folders named as
    defineview names them, holding nothing but its pages, are touched; one that can't be deleted is left
    """
    oldest = time.time() - TEMP_DAYS * 24 * 60 * 60
    try:
        root = temp_root()
        folders = [path for path in root.iterdir() if re.fullmatch("[0-9a-f]{12}", path.name)] \
            if _is_own_folder(root) else []
    except OSError:
        return
    for folder in folders:
        try:
            if not _is_own_folder(folder):
                continue
            pages = list(folder.iterdir())
            if all(page.suffix in (".html", ".tmp") and stat.S_ISREG(page.lstat().st_mode)
                   and page.lstat().st_mtime < oldest for page in pages) and folder.stat().st_mtime < oldest:
                for page in pages:
                    page.unlink()
                folder.rmdir()
        except OSError:
            continue


def open_in_browser(page: Path) -> None:
    """
    opens an HTML page in the default browser; on Windows, in the program that opens .html files. Only an .html page is
    opened: an .xml file would start defineview again when it is the default for .xml
    :param page: the page to open
    :raises DefineViewError: the page is not an .html file, or no browser could be started
    """
    page = _absolute(page)
    if page.suffix.lower() not in HTML_SUFFIXES:
        raise DefineViewError(f"{page} is not an .html file, so it was not opened.")
    if WINDOWS:
        _restore_dll_search()
        try:
            # the path, not its URL: Windows reads each %xx of a URL as one character, so it doesn't find a path with
            # accented or non-Latin characters
            os.startfile(page)
            return
        except OSError:
            pass  # no program opens .html files: webbrowser looks for a browser itself
    if not webbrowser.open(page.as_uri()):
        raise DefineViewError(f"No browser could be started to show {page}. Open that file in a browser.")


def _restore_dll_search() -> None:
    """
    undoes PyInstaller's SetDllDirectory, which a browser started from the executable would inherit, and so could load
    a DLL from the _internal folder
    """
    if getattr(sys, "frozen", False):
        import ctypes
        ctypes.windll.kernel32.SetDllDirectoryW(None)


def _may_replace(html_file: Path) -> bool:
    """whether html_file is free to write: nothing is there, or a page defineview wrote and no one has changed"""
    try:
        if not os.path.lexists(html_file):
            return True
        content = html_file.read_bytes()
    except OSError:
        return False
    page, marker = content[:-MARKER_LENGTH], content[-MARKER_LENGTH:]
    return marker == MARKER.format(hashlib.sha256(page).hexdigest()).encode("ascii")


def _is_own_folder(folder: Path) -> bool:
    """whether folder is a real folder, not a symlink, that belongs to this user; on Windows ownership isn't checked"""
    status = folder.lstat()
    return stat.S_ISDIR(status.st_mode) and (not hasattr(os, "getuid") or status.st_uid == os.getuid())


def _absolute(path: Path) -> Path:
    """the absolute path; abspath, not resolve(), which turns a mapped network drive into its UNC path"""
    return Path(os.path.abspath(path))


def _folder_key(path: Path) -> str:
    """a path in one spelling, for comparing paths: absolute, and on Windows lower case with \\ separators"""
    return os.path.normcase(os.path.abspath(path))
