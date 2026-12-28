from setuptools import Command, find_packages, setup
import sys

DESCRIPTION = "A Python package for ocean model validation and analysis"
LONG_DESCRIPTION = """

**Website and documentation: [plymouthmarinelaboratory.github.io/OceanVal](https://plymouthmarinelaboratory.github.io/OceanVal/)**

**oceanVal** is a Python package designed to automate the process of validating ocean models against observational datasets. It provides a suite of tools to facilitate the comparison of model outputs with various observational data sources, enabling researchers to assess model performance effectively. 

Core abilities of oceanVal include:

  - Matching model output variables to observational datasets 
  - Assessing spatial and temporal performance of ocean models 
  - Assessing model skill using a variety of statistical metrics 
  - Assessing extent of model biases 
  - Generating comprehensive validation reports in html format


"""

PROJECT_URLS = {
    "Documentation": "https://plymouthmarinelaboratory.github.io/OceanVal/",
    "Bug Tracker": "https://github.com/PlymouthMarineLaboratory/oceanVal/issues",
    "Source Code": "https://github.com/PlymouthMarineLaboratory/oceanVal",
}

extras_require: dict() = dict()

with open("requirements.txt") as f:
    REQUIREMENTS = [i.strip() for i in f if i.strip()]

setup(name='oceanval',
      version='0.7.4',
      description=DESCRIPTION,
      long_description=LONG_DESCRIPTION,
      long_description_content_type="text/markdown",
      python_requires='>=3.10',
      classifiers=[
        "License :: OSI Approved :: GNU General Public License v3 (GPLv3)",
        "Operating System :: POSIX :: Linux",
        "Operating System :: MacOS",
        'Programming Language :: Python :: 3.10',
        'Programming Language :: Python :: 3.11',
        'Programming Language :: Python :: 3.12',
        'Programming Language :: Python :: 3.13',
        'Programming Language :: Python :: 3.14'
    ],

      project_urls=PROJECT_URLS,
      url = "https://plymouthmarinelaboratory.github.io/OceanVal/",
      keywords = "ocean model validation, oceanography, ocean modelling, netCDF, model evaluation, NEMO, FVCOM, CMIP6, climate",
      author='Robert Wilson',
      maintainer='Robert Wilson',
      author_email='rwi@pml.ac.uk',
      include_package_data=True,
      package_data={
      'oceanval': ['data/*', 'release_figures.csv'] },

      packages = ["oceanval"],
      # both spellings open the OceanVal window (oceanval/app.py)
      entry_points = {
          "console_scripts": [
              "oceanval = oceanval.app:main",
              # macOS and Windows ignore the case of file names, so there the two
              # are one file, which pip would fail to replace on an upgrade
              *([] if sys.platform in ("darwin", "win32") else ["OceanVal = oceanval.app:main"]),
          ],
      },
      install_requires = REQUIREMENTS,
      extras_require = extras_require,
      zip_safe=False)
