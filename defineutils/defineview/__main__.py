import argparse
import contextlib
import io
import sys
import traceback
from pathlib import Path

from defineutils import __version__
from defineutils.definehtml import DefineHtmlGenerationError
from defineutils.defineview import DefineViewer, DefineViewError, delete_old_temp_pages, open_in_browser
from defineutils.defineview.defineview import HTML_SUFFIXES

WINDOWS = sys.platform == "win32"

# shown when defineview itself is started on Windows, where there is no console to print the help to
HOW_TO_USE = """defineview shows a define.xml in your browser. It has no window of its own.

To open a define.xml with it:
  1. Right-click the define.xml and choose Open with > Choose another app.
  2. Select this program, defineview.exe.

Or drag a define.xml file onto defineview.exe.

README.txt and https://github.com/swhume/defineutils have the details."""


def main():
    """
    shows each define.xml in the default browser and returns the exit code: 0 when the HTML was opened (or, with
    --no-open, written); 2 when it was not -- the define.xml is missing, is not well-formed Define-XML v2.1, or the
    HTML could not be written -- and a page saying why was opened instead; and 1 when an unexpected error occurred,
    with its traceback on that page. With several define.xml files, 1 if any was 1, otherwise 2 if any was 2. Problems
    also go to stderr when there is one; on Windows defineview has no console, so one with no page to show it is shown
    in a message box. Ctrl-C exits 130
    :return: int exit code
    """
    args = parse_args()
    codes = [show(Path(define), args) for define in args.defines]
    delete_old_temp_pages()
    return 1 if 1 in codes else max(codes)


def show(define: Path, args: argparse.Namespace) -> int:
    """
    shows one define.xml, or a page saying why it can't be shown
    :param define: Path to the define.xml
    :param args: the command-line parameters
    :return: int exit code, as main() describes
    """
    viewer = DefineViewer(define, temp=args.temp, out_file=Path(args.out) if args.out else None)
    code, problem = 0, None
    try:
        page = viewer.write_html()
    except DefineHtmlGenerationError as e:
        code, problem = 2, str(e)
    except Exception:
        code, problem = 1, traceback.format_exc()
    if sys.stderr is not None:
        if problem is not None:
            print(problem.rstrip(), file=sys.stderr)
        elif not args.temp and not args.out and page != viewer.html_beside:
            print(f"wrote {page}, because {viewer.html_beside} can't be written or is not a page defineview wrote",
                  file=sys.stderr)
    try:
        if problem is not None:
            page = viewer.write_error_page(problem, unexpected=code == 1)
        if not args.no_open:
            open_in_browser(page)
    except Exception as e:
        expected = isinstance(e, DefineViewError)
        reason = str(e) if expected else traceback.format_exc().rstrip()
        # with no page to show it on, the problem goes in the message too, unless it is already on stderr
        tell_user(reason if problem is None or sys.stderr is not None else f"{problem.rstrip()}\n\n{reason}")
        return code or (2 if expected else 1)
    return code


def parse_args() -> argparse.Namespace:
    """
    the command-line arguments. Without a console (defineview on Windows), what argparse prints -- the help,
    --version, a usage error -- is shown with tell_user instead of being lost, and starting defineview without a
    define.xml, as a double-click on defineview itself does, shows how to use it
    :return: the argparse object with the command-line parameters
    """
    if sys.stdout is not None and sys.stderr is not None:
        return set_cmd_line_args()
    if len(sys.argv) == 1:
        tell_user(HOW_TO_USE, error=False)
        sys.exit(2)
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed), contextlib.redirect_stderr(printed):
            return set_cmd_line_args()
    except SystemExit as e:
        tell_user(printed.getvalue().rstrip(), error=bool(e.code))
        raise


def set_cmd_line_args():
    """
    get the command-line arguments needed to show a define.xml in the browser; the define.xml is positional, since
    that is how Windows passes the file opened with defineview, or each file dropped on it
    :return: return the argparse object with the command-line parameters
    """
    parser = argparse.ArgumentParser(
        prog="defineview",
        description="renders a define.xml as HTML and opens it in the default browser. The HTML is written beside the "
                    "define.xml as <define name>.html, or to the temp folder when that folder can't be written to or "
                    "already has a file of that name that defineview didn't write. "
                    "On Windows, choose defineview once with a define.xml's right-click > Open with, to open "
                    "define.xml files with a double-click.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("defines", nargs="*", metavar="define.xml",
                        help="path and file name of the define.xml file; each one is shown when there are several")
    where = parser.add_mutually_exclusive_group()
    where.add_argument("--temp", help="write the HTML to the temp folder rather than beside the define.xml; its "
                       "links to datasets and documents still point to the define.xml's folder", dest="temp",
                       action="store_true")
    where.add_argument("-o", "--out", help="path and file name of the .html file to write, replacing any file there",
                       dest="out", default=None)
    parser.add_argument("--no-open", help="write the HTML without opening it in the browser", dest="no_open",
                        action="store_true")
    args = parser.parse_args()
    if not args.defines:
        # starting defineview itself, rather than opening a define.xml with it, shows how to use it
        parser.print_help()
        parser.exit(2)
    if args.out is not None:
        if len(args.defines) > 1:
            parser.error("-o/--out takes one define.xml, not several")
        if Path(args.out).suffix.lower() not in HTML_SUFFIXES:
            parser.error("-o/--out must name an .html file")
    return args


def tell_user(message: str, error: bool = True) -> None:
    """
    shows a message that has no page to go on: on stderr when there is one, otherwise on Windows in a message box,
    since defineview is built without a console there
    :param error: whether the message box has the error icon rather than the information icon
    """
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    elif WINDOWS:
        _message_box(message, error)


def _message_box(message: str, error: bool) -> None:
    """a message box in front of the other windows, which waits until the user closes it"""
    import ctypes
    mb_iconerror, mb_iconinformation, mb_setforeground = 0x10, 0x40, 0x10000
    ctypes.windll.user32.MessageBoxW(None, message, "defineview",
                                     (mb_iconerror if error else mb_iconinformation) | mb_setforeground)


def run():
    """
    the entry point for both the defineview command and python -m: exits with main()'s code. The command calls run()
    directly, never this module's __main__ block, so Ctrl-C is handled here
    """
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        # 130 == 128 + SIGINT, the conventional Ctrl-C status
        sys.exit(130)


if __name__ == "__main__":
    run()
