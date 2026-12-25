from pathlib import Path

from streamlit.testing.v1 import AppTest


def dashboard():
    return AppTest.from_file(str(Path(__file__).parents[1] / "ui.py"), default_timeout=15).run()


def test_invalid_repository_error_clears_when_source_changes():
    app = dashboard()
    app.button[0].click().run()
    assert "repository URL" in app.error[0].value
    app.segmented_control[0].set_value("GitHub pull request").run()
    assert not app.exception and not app.error
    assert app.text_input[0].label == "Pull request URL"


def test_example_search_and_source_reset():
    app = dashboard()
    app.button[1].click().run()
    assert not app.exception
    assert app.session_state["review"][1] == "app/db.py"
    app.text_input(key="finding_search").set_value("no-such-rule").run()
    assert "No displayed findings" in app.info[0].value
    next(b for b in app.button if b.label == "Clear filters").click().run()
    assert app.text_input(key="finding_search").value == ""
    app.segmented_control[0].set_value("Public repository").run()
    assert not app.exception
    assert "review" not in app.session_state
