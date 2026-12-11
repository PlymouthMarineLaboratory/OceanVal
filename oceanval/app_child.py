"""The process the oceanval command runs matchup, validate, compare,
analyze and the simulation monitor in.

    python -m oceanval.app_child script <path>
    python -m oceanval.app_child matchup <path>
    python -m oceanval.app_child validate <arguments as JSON>
    python -m oceanval.app_child compare <arguments as JSON>
    python -m oceanval.app_child analyze <path>
    python -m oceanval.app_child monitor <path>
    python -m oceanval.app_child expand <arguments as JSON>

monitor runs the script the window wrote for the simulation monitor (see
oceanval.monitor_app), which keeps going until it is stopped. The last fills the data store (see oceanval.store_expand). The first runs a script create_recipes wrote, the second runs one without
its validate() call, which the window makes afterwards with the report
options chosen once the matchups are checked, the third validate(), the
fourth compare(), and the fifth the analysis script the window wrote (see
oceanval.analysis_app). What
they print is shown in the oceanval window (see oceanval.app), which reads
it from this process's stdout. A question asked through oceanval.prompts is
written there as one line, QUESTION_MARKER followed by the question as JSON,
and the answer given in the window is read back from stdin: a line as
typed, or ANSWER_MARKER followed by {"answer": ..., "settings": {...}} as
JSON, for an answer that comes with settings (see oceanval.prompts.Answer).
How the run is going, told through oceanval.prompts.tell, is a line of its
own too, PROGRESS_MARKER followed by the news as JSON, which needs no answer.
"""

import json
import runpy
import sys
import webbrowser

QUESTION_MARKER = "\x1eoceanval-question "
ANSWER_MARKER = "\x1eoceanval-answer "
PROGRESS_MARKER = "\x1eoceanval-progress "


def _ask_the_window(question, choices, details=None):
    # whatever was printed before the question belongs above it
    sys.stdout.flush()
    sys.stderr.flush()
    asked = {"question": question, "choices": choices}
    if details is not None:
        asked["details"] = details
    out = sys.__stdout__
    out.write(QUESTION_MARKER + json.dumps(asked))
    out.write("\n")
    out.flush()
    answer = sys.stdin.readline()
    if not answer:
        raise EOFError("The oceanval window stopped before the question was answered")
    answer = answer.rstrip("\r\n")
    if answer.startswith(ANSWER_MARKER):
        from oceanval.prompts import Answer

        given = json.loads(answer[len(ANSWER_MARKER) :])
        return Answer(given["answer"], given.get("settings"))
    return answer


def _tell_the_window(news):
    # in its place among what was printed
    sys.stdout.flush()
    sys.stderr.flush()
    out = sys.__stdout__
    out.write(PROGRESS_MARKER + json.dumps(news))
    out.write("\n")
    out.flush()


def _say_where(url, *args, **kwargs):
    """Stands in for webbrowser.open where no web browser can be opened."""
    print(f"Open this in a web browser to see it: {url}")
    return False


def _validate_later(*args, **kwargs):
    """Stands in for the script's validate(), which the window makes once
    the script has finished."""
    print("The report is built next, with the options chosen in the OceanVal window.")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] not in ("script", "matchup", "validate", "compare", "analyze", "simcompare", "monitor", "expand"):
        sys.exit(
            "usage: python -m oceanval.app_child script <path>\n"
            "       python -m oceanval.app_child matchup <path>\n"
            "       python -m oceanval.app_child validate <arguments as JSON>\n"
            "       python -m oceanval.app_child compare <arguments as JSON>\n"
            "       python -m oceanval.app_child analyze <path>\n"
            "       python -m oceanval.app_child simcompare <path>\n"
            "       python -m oceanval.app_child monitor <path>\n"
            "       python -m oceanval.app_child expand <arguments as JSON>"
        )
    kind, argument = argv

    import oceanval
    from oceanval import prompts
    from oceanval.recipes_gui import _can_open_browser

    if not _can_open_browser():
        # validate and compare open their reports themselves, and without a
        # display webbrowser falls back on a text browser, which would wait
        # for keys that never come
        webbrowser.open = _say_where

    with prompts.answered_by(_ask_the_window), prompts.told_by(_tell_the_window, PROGRESS_MARKER):
        if kind in ("analyze", "simcompare", "monitor"):
            sys.argv = [argument]
            runpy.run_path(argument, run_name="__main__")
        elif kind in ("script", "matchup"):
            if kind == "matchup":
                oceanval.validate = _validate_later
            # the window shows the matchups to check before anything is
            # matched up, so the servers are not waited on to register them
            oceanval.parsers.check_servers = False
            sys.argv = [argument]
            runpy.run_path(argument, run_name="__main__")
        elif kind == "expand":
            # fills the data store without a matchup (see oceanval.store_expand)
            from oceanval import store_expand

            store_expand.run(**json.loads(argument))
        elif kind == "compare":
            oceanval.compare(**json.loads(argument))
        else:
            oceanval.validate(**json.loads(argument))


if __name__ == "__main__":
    main()
