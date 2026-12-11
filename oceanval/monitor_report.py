"""The simulation monitor's report (see oceanval.sim_monitor): a summary of what
the checks found, with the surface means of every variable, then a page for
each variable with its surface mean and its minimum and maximum through time.

It is the analysis report's book (see oceanval.analysis and
oceanval.analysis_report) with templates of its own, and it is brought up to
date rather than built once: each time the monitor has read new files, the
summary and the pages of the variables with new time steps are run again, and
the navigation of every page is written again with a note of when, and of the
date the output has reached. The pages read what the monitor keeps
(monitor.json and its cache), so they draw quickly and read no model output.

    <folder>/report/                 the book
    <folder>/report/build.log        what the kernel and nbconvert printed as the pages were built
    <folder>/report.html             a link to the report's first page
"""

import datetime
import os
import shutil

REPORT = "report"
REPORT_LINK = "report.html"
LANDING = "000_summary"
# the page listing the credible bounds and their sources, after the summary
BOUNDS_PAGE = "000_credible_bounds"
LOG = "build.log"
SUMMARY = "monitor_summary.ipynb"
TEMPLATE = "monitor_template.ipynb"
BOUNDS_TEMPLATE = "monitor_bounds.ipynb"
# how long a page may take to run, in seconds
PAGE_TIMEOUT = 500


def page_name(number, entry):
    """The name of the page of the variable entry, the number-th."""
    return f"{number:03d}_{entry['key']}"


def landing_page(folder):
    """The report's first page, the summary."""
    return os.path.join(folder, REPORT, "_build", "html", "notebooks", f"{LANDING}.html")


def _toc(book_dir, pages):
    with open(os.path.join(book_dir, "_toc.yml"), "w") as file:
        file.write("format: jb-book\nroot: intro\nparts:\n")
        file.write("- caption: Summary\n  chapters:\n")
        file.write(f"  - file: notebooks/{LANDING}.ipynb\n")
        file.write(f"  - file: notebooks/{BOUNDS_PAGE}.ipynb\n")
        if pages:
            file.write("- caption: Variables\n  chapters:\n")
            for page in pages:
                file.write(f"  - file: notebooks/{page}.ipynb\n")


def banner(info):
    """The note at the top of every page: when the report was brought up to
    date, the date the output has reached, and whether the monitor is still
    looking for new files."""
    from oceanval import live, sim_monitor, monitor_checks

    latest = max(
        (entry["latest"] for entry in info["variables"] if entry.get("latest")),
        key=monitor_checks.decimal_year,
        default=None,
    )
    when = datetime.datetime.fromisoformat(info["updated"]).strftime("%H:%M on %-d %B %Y")
    reached = f"with the simulation's output to {monitor_checks.date_of(latest)}" if latest else "with no output read yet"
    if info.get("watch") is False or info.get("state") == sim_monitor.STOPPED:
        more = "The monitor has stopped: start it again to bring the report up to date."
    else:
        more = "The monitor reads each output file as the simulation finishes it: reload the page to see the latest."
    return live.banner_html("Simulation monitor", f"brought up to date at {when}, {reached}. {more}")


def _link(folder):
    link = os.path.join(folder, REPORT_LINK)
    if os.path.lexists(link):
        os.remove(link)
    os.symlink(os.path.relpath(landing_page(folder), folder), link)


def _execute(paths, log):
    """Run the notebooks, keeping what they show in them, in one kernel, one
    after the other. nbconvert starts a kernel for each notebook, which holds
    some 300 MB and spends most of its time importing: four of them at once
    made the monitor's memory jump by more than a gigabyte every time the
    report was brought up to date, and one kernel for every page is quicker
    than they were (measured 2026-12-11). A monitor is left running for
    weeks, so its report is built with the least it can be."""
    import nbformat
    from jupyter_client.manager import KernelManager
    from nbclient import NotebookClient

    import oceanval

    folder = os.path.dirname(paths[0])
    manager = KernelManager(kernel_name=nbformat.read(paths[0], as_version=4).metadata.get("kernelspec", {}).get("name", "python3"))
    manager.start_kernel(cwd=folder, stdout=log, stderr=log)
    try:
        for path in paths:
            notebook = nbformat.read(path, as_version=4)
            # nothing the page before made is left for this one to pick up by mistake
            notebook.cells.insert(0, nbformat.v4.new_code_cell("get_ipython().run_line_magic('reset', '-f')"))
            client = NotebookClient(
                notebook, km=manager, timeout=PAGE_TIMEOUT, allow_errors=True, resources={"metadata": {"path": folder}}
            )
            try:
                client.execute()
            finally:
                # nbclient stops the kernel client it made only when it started the
                # kernel itself; given ours, it leaves the client's sockets and
                # heartbeat thread open, some ten files a page, every time the
                # report is built, until the monitor runs out of open files
                if client.kc is not None:
                    client.kc.stop_channels()
                    client.kc = None
            del notebook.cells[0]
            nbformat.write(notebook, path)
    finally:
        manager.shutdown_kernel(now=True)
    oceanval._remove_diagnostic_outputs(paths)


def _run(paths, raw_dir, log):
    """Run the notebooks and write their pages."""
    import oceanval

    _execute(paths, log)
    oceanval._notebooks_to_html(paths, raw_dir, log=log)


def build(folder, info, keys=None):
    """Build the report of the monitor in folder (its oceanval_monitor
    folder), or bring it up to date. info is what the monitor has just saved
    (see oceanval.sim_monitor.load); keys the variables with new time steps, whose
    pages are run again, or None to run every page. The summary is always run
    again. Returns the report's first page."""
    from oceanval import analysis

    folder = os.path.abspath(folder)
    book_dir = os.path.join(folder, REPORT)
    notebooks_dir = os.path.join(book_dir, "notebooks")
    raw_dir = os.path.join(book_dir, "_build", "raw")
    html_dir = os.path.join(book_dir, "_build", "html")
    os.makedirs(notebooks_dir, exist_ok=True)
    wordmark = os.path.join(book_dir, "oceanval_wordmark.svg")
    if not os.path.exists(wordmark):
        shutil.copyfile(analysis._data("oceanval_wordmark.svg"), wordmark)

    entries = list(info["variables"])
    pages = [page_name(number, entry) for number, entry in enumerate(entries, start=1)]
    # the pages of variables no longer monitored go
    for directory, ending in ((notebooks_dir, ".ipynb"), (raw_dir, ".html"), (os.path.join(html_dir, "notebooks"), ".html")):
        if os.path.isdir(directory):
            for name in os.listdir(directory):
                if name.endswith(ending) and name[: -len(ending)] not in (LANDING, BOUNDS_PAGE, *pages):
                    os.remove(os.path.join(directory, name))

    written = []
    summary = os.path.join(notebooks_dir, f"{LANDING}.ipynb")
    analysis._fill_notebook(analysis._data(SUMMARY), summary, {"template_folder": folder})
    written.append(summary)
    # the bounds are listed every time: they can change when the monitor is started again
    listed = os.path.join(notebooks_dir, f"{BOUNDS_PAGE}.ipynb")
    analysis._fill_notebook(analysis._data(BOUNDS_TEMPLATE), listed, {"template_folder": folder})
    written.append(listed)
    for page, entry in zip(pages, entries):
        path = os.path.join(notebooks_dir, f"{page}.ipynb")
        built = os.path.exists(path) and os.path.exists(os.path.join(raw_dir, f"{page}.html"))
        if keys is not None and entry["key"] not in keys and built:
            continue
        analysis._fill_notebook(
            analysis._data(TEMPLATE),
            path,
            {"template_key": entry["key"], "template_title": entry["name"], "template_folder": folder},
        )
        written.append(path)
    analysis._finish_notebooks(written)

    with open(os.path.join(book_dir, LOG), "a") as log:
        log.write(f"\n---- {datetime.datetime.now().isoformat(timespec='seconds')}: {len(written)} page(s) ----\n")
        log.flush()
        _run(written, raw_dir, log)
    return bind(folder, info)


def bind(folder, info):
    """Write the report's pages again from what nbconvert made of them, with
    the navigation to them all and the note at their top (see banner). No page
    is run. Returns the report's first page."""
    import oceanval

    folder = os.path.abspath(folder)
    book_dir = os.path.join(folder, REPORT)
    notebooks_dir = os.path.join(book_dir, "notebooks")
    raw_dir = os.path.join(book_dir, "_build", "raw")
    pages = [page_name(number, entry) for number, entry in enumerate(info["variables"], start=1)]
    _toc(book_dir, pages)
    stems = [stem for stem in (LANDING, BOUNDS_PAGE, *pages) if os.path.exists(os.path.join(raw_dir, f"{stem}.html"))]
    if not stems:
        raise RuntimeError(f"No page of the report could be built. See {os.path.join(book_dir, LOG)}.")
    html_dir = os.path.join(book_dir, "_build", "html")
    os.makedirs(os.path.join(html_dir, "notebooks"), exist_ok=True)
    # beside the pages, as for the analysis report
    shutil.copyfile(
        os.path.join(book_dir, "oceanval_wordmark.svg"), os.path.join(html_dir, "notebooks", "oceanval_wordmark.svg")
    )
    oceanval._write_offline_report_pages(
        html_dir,
        [os.path.join(notebooks_dir, f"{stem}.ipynb") for stem in stems],
        raw_dir=raw_dir,
        banner=banner(info),
        gallery=True,
    )
    _link(folder)
    return landing_page(folder)
