"""Identity of the current beta source, shared by UI and portable builder."""

PREVIEW_BUILD = 82
# The 1.0.0 beta series uses build 50 + beta number.
VERSION_LABEL = f'v1.0.0 Beta {PREVIEW_BUILD - 50}'
PORTABLE_LABEL = f'{VERSION_LABEL} \u00b7 Portable'
