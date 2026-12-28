""""Dungeon missing or wrong? Tell us": a report file with WildStar's notes, for the user to share."""

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox, QWidget

from .. import APP_TITLE, REPO_URL, logs

TELL_TEXT = "Dungeon missing or wrong? Tell us"


def tell_us(parent: QWidget, span: tuple[float, float] | None = None):
    """Says what the file would have in it, makes it, shows where it is and opens the project's issues
    page. span: the picked clip's session (start, end), to choose between it and the last one.
    Nothing is sent."""
    if span:
        box = QMessageBox(QMessageBox.Question, APP_TITLE, "Which session is it about?", parent=parent)
        last = box.addButton("The last one", QMessageBox.AcceptRole)
        this = box.addButton("This clip's", QMessageBox.AcceptRole)
        box.addButton(QMessageBox.Cancel)
        box.exec()
        if box.clickedButton() not in (last, this):
            return
        span = span if box.clickedButton() is this else None
    if QMessageBox.question(
            parent, APP_TITLE, "This makes a text file about your WildStar session, for you to share.\n\n"
            + "\n\n".join(logs.WILDSTAR_REPORT) + "\n\nNothing is sent. Make the file?") != QMessageBox.Yes:
        return
    folder = logs.default_report_folder()
    try:
        path = logs.write_report(folder, wildstar=True, span=span)
    except OSError as e:
        QMessageBox.warning(parent, APP_TITLE, f"Couldn't write the file: {e}")
        return
    QMessageBox.information(
        parent, APP_TITLE, f"Saved {path.name} in {folder}.\n\nNext, that folder and the project's page "
        "open. Read the file, then drag it into a new issue and say which dungeon it was.")
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
    QDesktopServices.openUrl(QUrl(f"{REPO_URL}/issues"))
