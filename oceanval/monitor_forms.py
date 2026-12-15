"""The boxes of the oceanval window's simulation monitor steps (see
oceanval.monitor_app), their checks, and the script the window writes."""

import datetime
import os

from oceanval import analysis, history_forms, sim_monitor
from oceanval import time_res as time_resolution

# the most variables one monitor follows from the window
MOST_ROWS = 200
# how often the window's monitor looks for new files, in minutes, until the box is changed
DEFAULT_MINUTES = "5"
# the last page's boxes
BOXES = ("cores", "missing_from", "missing_to", "minutes", "out_dir", "out")
# whether to add the monitor to the history, and its name there (see oceanval.history_forms)
HISTORY_BOXES = ("add_to_history", "work_name")


def default_form(cwd):
    from oceanval.app import free_name

    return {
        "cores": "", "missing_from": "", "missing_to": "", "minutes": DEFAULT_MINUTES, "out_dir": cwd,
        # a name no script has yet, so an earlier one is not written over
        "out": free_name(cwd, "monitor"),
        **{name: history_forms.defaults()[name] for name in HISTORY_BOXES},
    }


def clean_form(form, cwd):
    """The last page's boxes as sent, each a string."""
    kept = default_form(cwd)
    if isinstance(form, dict):
        for name in BOXES:
            if isinstance(form.get(name), (str, int, float)) and not isinstance(form.get(name), bool):
                kept[name] = str(form[name]).strip()
        kept.update({name: history_forms.clean(form)[name] for name in HISTORY_BOXES})
    return kept


def clean_rows(rows):
    """The variables step's rows as sent: {"name", "model_variable", "files"
    (the pattern of the files it is read from, "" for the coarsest),
    "filled" (whether OceanVal filled it in)}."""
    kept = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        kept.append({
            "name": str(row.get("name") or "").strip(),
            "model_variable": str(row.get("model_variable") or "").strip(),
            "files": str(row.get("files") or "").strip(),
            "filled": bool(row.get("filled")),
        })
    return kept[:MOST_ROWS]


def preset_rows(presets):
    """The rows the variables step starts with: every variable OceanVal knows
    that the simulation holds (see oceanval.analysis_forms.presets), each read
    from its coarsest output."""
    return [
        {"name": preset["name"], "model_variable": preset["model_variable"], "files": "", "filled": True}
        for preset in presets or []
        if preset.get("model_variable")
    ]


def resolution_text(time_res):
    """A time resolution as the Files list says it: "monthly", "daily", "every 5 days"."""
    return analysis._resolution_text(time_res) if time_res else "time resolution not known"


def streams_of(model_variable, streams, resolutions):
    """The files a variable can be read from: (rows, default), rows as
    [{"pattern", "time_res", "label", "files": how many}], coarsest first, and
    the pattern the monitor reads when none is asked for. streams is what
    oceanval.analysis.streams found, resolutions the time resolution of each
    by its pattern. Raises ValueError, as oceanval.analysis.place does, if the
    simulation does not hold the variable."""
    holding = analysis.place(model_variable, streams)
    rows = sorted(
        (
            {
                "pattern": stream["pattern"],
                "time_res": resolutions.get(stream["pattern"]),
                "label": resolution_text(resolutions.get(stream["pattern"])).capitalize(),
                "files": len(stream["files"]),
            }
            for stream in holding
        ),
        key=lambda row: (-time_resolution.sort_key(row["time_res"] or time_resolution.MONTHLY), -row["files"], row["pattern"]),
    )
    chosen, _ = sim_monitor.choose_stream(holding, None, lambda stream: resolutions.get(stream["pattern"]))
    return rows, chosen["pattern"]


def check_rows(rows, streams, resolutions):
    """The variables step's rows, checked against the simulation's streams:
    (variables, files, errors). variables is {name: model variable} and files
    {name: pattern} for the rows not read from their coarsest output, as
    oceanval.monitor() takes them; errors is {row number as text: {"name",
    "model_variable", "files": why}} for the rows that cannot be used, or
    {"rows": why} if there are none."""
    variables, files, errors, keys = {}, {}, {}, {}
    for number, row in enumerate(rows):
        name, model_variable = row["name"], row["model_variable"]
        if not name and not model_variable:
            continue
        found = {}
        key = analysis.variable_key(name) if name else ""
        if not name:
            found["name"] = "Give this variable a name."
        elif not key:
            found["name"] = "The name needs a letter or a digit in it."
        elif key in keys:
            found["name"] = f"This is the same name as {keys[key]}: give it another."
        if not model_variable:
            found["model_variable"] = "Give the model variable holding it."
        else:
            try:
                # under a name of its own, so that what is said here is about the model variable alone
                sim_monitor.check_variables({"it": model_variable})
                offered, default = streams_of(model_variable, streams, resolutions)
                if row["files"] and row["files"] not in [one["pattern"] for one in offered]:
                    found["files"] = "These files do not hold it: choose again."
                elif row["files"] and row["files"] != default:
                    files[name] = row["files"]
            except ValueError as error:
                text = str(error)
                found["model_variable"] = text.partition(": ")[2] or text if text.startswith("it: ") else text
        if found:
            errors[str(number)] = found
        else:
            keys[key] = name
            variables[name] = model_variable
    if not variables and not errors:
        errors["rows"] = "Give at least one variable to monitor."
    return variables, files, errors


def check_minutes(text):
    """How often to look for new files, in minutes as typed: (seconds, error)."""
    try:
        minutes = float(str(text).strip())
    except ValueError:
        return None, "Give the minutes between two looks for new files, a number."
    if not minutes > 0 or minutes > 24 * 60:
        return None, "Give a number of minutes above 0, and no more than a day's (1440)."
    return minutes * 60, None


def check_output(form, cwd):
    """Where the monitor keeps what it reads, the script, and whether to add
    the monitor to the history: ({"out_dir", "out"} as full paths and
    "history_name", the name to give it there (None if it is not to be kept),
    errors by box). An empty directory box is the directory worked in."""
    from oceanval.app import _path

    arguments, errors = {}, {}
    out_dir = _path(form["out_dir"] or ".", cwd)
    if os.path.isfile(out_dir):
        errors["out_dir"] = "This is a file, not a directory."
    else:
        arguments["out_dir"] = out_dir
    if not form["out"]:
        errors["out"] = "Enter the file to write the script to."
    elif os.path.isdir(_path(form["out"], cwd)):
        errors["out"] = "This is a directory. Add the name of the script."
    else:
        arguments["out"] = _path(form["out"], cwd)
    name, history_errors = history_forms.check(form, history_forms.MONITOR, arguments.get("out_dir"))
    errors.update(history_errors)
    arguments["history_name"] = name
    return arguments, errors


def arguments(setup, variables, files, cores, as_missing, seconds, out_dir, history_name=None):
    """What oceanval.monitor() is called with, from the steps' checked answers.
    history_name is the name to give the monitor in the history, if it is to
    be kept (monitor()'s name)."""
    made = {
        "sim_dir": setup["simdir"],
        "variables": dict(variables),
        "n_dirs_down": setup["ndown"],
    }
    if setup.get("exclude"):
        made["exclude"] = list(setup["exclude"])
    if setup.get("require"):
        made["require"] = list(setup["require"])
    if files:
        made["files"] = dict(files)
    if as_missing is not None:
        made["as_missing"] = as_missing
    made["cores"] = cores
    made["interval"] = int(seconds) if float(seconds).is_integer() else seconds
    made["out_dir"] = out_dir
    if history_name:
        made["name"] = history_name
    return made


def script_text(arguments):
    """The script that runs the monitor, which the window writes and runs,
    and which can be left running from a terminal: it carries on from what
    the monitor has kept."""
    lines = [
        f"# An OceanVal simulation monitor, written by the oceanval window on {datetime.date.today().isoformat()}.",
        "# It keeps going until it is stopped (Ctrl+C), reading each output file once the simulation has",
        "# finished it. Run it with: python <this file>   (or leave it running: nohup python <this file> &)",
        "# Started again, it carries on from what it has read.",
        "import oceanval",
        "",
        'if __name__ == "__main__":',
        "    oceanval.monitor(",
    ]
    for name, value in arguments.items():
        if isinstance(value, dict) and value:
            # a line for each variable
            lines.append(f"        {name}={{")
            lines.extend(f"            {key!r}: {entry!r}," for key, entry in value.items())
            lines.append("        },")
        else:
            lines.append(f"        {name}={value!r},")
    lines.append("    )")
    return "\n".join(lines) + "\n"


def output_folder(out_dir):
    """The monitor's folder in out_dir, and whether one is there already (it is carried on from)."""
    folder = os.path.join(out_dir, sim_monitor.FOLDER)
    return folder, os.path.isdir(folder)
