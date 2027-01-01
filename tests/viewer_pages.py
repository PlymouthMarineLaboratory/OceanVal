"""What the browser tests of the simulation viewer share: saying what a panel is to show (see ViewerPanel in oceanval_app.html)."""


def ask_for_files(tab, number=1):
    """A panel that shows nothing yet is to show netCDF files: its box opens."""
    tab.click(f"[data-panel='{number}'] [data-source=netcdf]")
    tab.wait_for_selector(f"[data-panel='{number}'] #vw-setup-pop:not([hidden])")


def ask_for_store(tab, number=1):
    """A panel that shows nothing yet is to show a dataset of the data store: its lists are filled."""
    tab.click(f"[data-panel='{number}'] [data-source=store]")
    # (in the column that maps moving together share, if they do)
    tab.wait_for_function("() => [...document.querySelectorAll('[data-vw=ds-variable]')].some((list) => list.offsetParent && list.options.length)"
                          " || [...document.querySelectorAll('[data-vw=plot-empty]')].some((one) => one.offsetParent && one.textContent.includes('Preferences'))")


def add_files(tab, number):
    """A panel more, for netCDF files."""
    tab.click("#vw-add")
    ask_for_files(tab, number)
