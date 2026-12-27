"""Clinical reference rules, kept as data so they can be reviewed without reading SQL."""

# Different spellings of the same unit.
UNIT_ALIASES = {
    "[iU]/L": "U/L",
    "IU/L": "U/L",
    "K/uL": "10*3/uL",
    "ng/dl": "ng/dL",
    "mg/dl": "mg/dL",
    "g/dl": "g/dL",
    "percent": "%",
}

# code: (standard unit, lowest possible value, highest possible value).
# Limits are deliberately wide. They catch impossible results, not unusual ones.
# A test not listed here uses the most common unit found for it in the data.
LAB_RULES = {
    "4548-4": ("%", 2, 20),  # HbA1c
    "10834-0": ("g/dL", 0, 15),  # Globulin
    "33914-3": ("mL/min/{1.73_m2}", 0, 250),  # eGFR
    "2339-0": ("mg/dL", 1, 2000),  # Glucose, blood
    "2345-7": ("mg/dL", 1, 2000),  # Glucose, serum
    "8302-2": ("cm", 20, 260),  # Height
    "29463-7": ("kg", 0.2, 650),  # Weight
}

# (code, from unit, to unit, multiply by, then add)
CONVERSIONS = [
    ("4548-4", "mmol/mol", "%", 0.09148, 2.152),  # IFCC to NGSP
    ("10834-0", "g/L", "g/dL", 0.1, 0),
    ("2339-0", "mmol/L", "mg/dL", 18.016, 0),
    ("2345-7", "mmol/L", "mg/dL", 18.016, 0),
    ("8302-2", "m", "cm", 100, 0),
    ("29463-7", "g", "kg", 0.001, 0),
]

# (code, label in file, correct label, only when value is below)
# The number is already right and only the label is wrong, so the value is kept.
# Globulin: normal is about 2-3.5 g/dL, which is 20-35 g/L. A "2.7 g/L" is really g/dL.
# eGFR: LOINC 33914-3 is by definition normalised to 1.73 m2 of body surface.
LABEL_FIXES = [
    ("10834-0", "g/L", "g/dL", 10),
    ("33914-3", "mL/min", "mL/min/{1.73_m2}", 1e9),
]

# Products named by brand, or written in a way the general rules cannot simplify.
BRANDS = {
    "heparin": "heparin",
    "nitrofurantoin": "nitrofurantoin",
    "cyclosporine": "cyclosporine",
    "rocuronium": "rocuronium",
    "glucophage": "metformin",
    "humulin": "insulin isophane / insulin regular",
    "jolivette": "norethindrone",
    "camila": "norethindrone",
    "errin": "norethindrone",
    "natazia": "dienogest / estradiol valerate",
    "yaz": "drospirenone / ethinyl estradiol",
    "levora": "ethinyl estradiol / levonorgestrel",
    "seasonique": "ethinyl estradiol / levonorgestrel",
    "trinessa": "ethinyl estradiol / norgestimate",
    "ortho tri-cyclen": "ethinyl estradiol / norgestimate",
    "norinyl": "mestranol / norethindrone",
    "estrostep": "ethinyl estradiol / ferrous fumarate / norethindrone",
    "mirena": "levonorgestrel",
    "kyleena": "levonorgestrel",
    "liletta": "levonorgestrel",
    "nuvaring": "ethinyl estradiol / etonogestrel",
    "verzenio": "abemaciclib",
    "pulmozyme": "dornase alfa",
}

# Salt names dropped from the end of an ingredient: "metformin hydrochloride" -> "metformin".
SALTS = {
    "hydrochloride", "hydrocholoride", "hydrobromide", "sodium", "potassium",
    "succinate", "maleate", "bitartrate", "sulfate", "acetate", "propionate",
    "monohydrate",
}
# Here the "salt" is part of what the drug is.
KEEP_WHOLE = {"ferrous sulfate"}
