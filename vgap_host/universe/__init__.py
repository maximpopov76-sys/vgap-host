"""Universe generators for the XYPlan map types.

Each ``tNN_<name>.py`` module describes one universe type and follows the
contract documented in :mod:`vgap_host.universe.base`.  There is deliberately
no shared registry here: ``vgap_host.mapgen`` imports the modules by name, so
several modules can be written independently without touching one file.
"""
