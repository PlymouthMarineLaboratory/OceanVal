"""The two types of ocean model OceanVal asks about at the start of Analyze and
of the matchups: physics-only (an ocean general circulation model run without
biogeochemistry, as CMIP6's OMIP runs are) and physics coupled with
biogeochemistry (NEMO-ERSEM, NEMO-PISCES, NEMO-MEDUSA...).

A coupled model is offered everything, since it has the physics too. A
physics-only model is offered only the variables such a model writes
(PHYSICS_VARIABLES), and neither phenology nor community composition, which
are of the plankton. A variable only the user's own recipes or data know is
offered to both: OceanVal cannot tell what it is.
"""

PHYSICS = "physics"
BIOGEOCHEMISTRY = "biogeochemistry"
KINDS = (PHYSICS, BIOGEOCHEMISTRY)

# the built-in variables a physics-only model has: stratification is worked
# out from temperature and salinity, and sea ice is from the sea-ice model run
# with the ocean. Oxygen is not one: an ocean general circulation model carries
# it only with a biogeochemistry module
PHYSICS_VARIABLES = frozenset({"temperature", "salinity", "stratification", "siconc"})

# the built-in variables of biogeochemistry: those of the validation recipes,
# and the types of plankton the model's names are known for
# (oceanval.variable_identify) but no recipe is for
BIOGEOCHEMISTRY_VARIABLES = frozenset(
    {
        "alkalinity", "ammonium", "aou", "chlorophyll", "co2flux", "dic", "doc", "iron", "kd490",
        "macrobenthos", "mesozooplankton", "nitrate", "o2sat", "omegaaragonite",
        "omegacalcite", "oxygen", "pco2", "ph", "phosphate", "poc", "silicate",
        "diatoms", "picophytoplankton", "microzooplankton", "bacteria",
    }
)

# physics a model writes that no observations are built in for, offered as
# names in Analyze and Compare simulations (for both types of model), found
# by oceanval.variable_identify: {variable: its name in the window}
ANALYSIS_PHYSICS = {
    "ssh": "Sea surface height",
    "mld": "Mixed layer depth",
    "sithick": "Sea-ice thickness",
    # along the model's grid, which is not east and north everywhere
    "uo": "Zonal current",
    "vo": "Meridional current",
    "hfds": "Net surface heat flux",
}

# the analyses of Analyze and Compare simulations that are of the plankton
BIOGEOCHEMISTRY_ANALYSES = frozenset({"phenology", "community"})


def is_physics(model_type):
    """Whether model_type is physics-only."""
    return model_type == PHYSICS


def shown(variable, model_type):
    """Whether variable is offered for a model of model_type: every variable
    for a coupled model (or one whose type is not known, None); for a
    physics-only model, its physics, and any variable OceanVal has not built
    in (one of the user's own)."""
    if not is_physics(model_type):
        return True
    return variable not in BIOGEOCHEMISTRY_VARIABLES


def analysis_shown(kind, model_type):
    """Whether the analysis kind (oceanval.analysis_app's kinds, e.g.
    "phenology") is offered for a model of model_type."""
    return not (is_physics(model_type) and kind in BIOGEOCHEMISTRY_ANALYSES)
