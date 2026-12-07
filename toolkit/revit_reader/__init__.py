"""Revit reader for the toolkit (docs/reader_design.md).

revit_io.py is the only module that imports the Revit API. Importing this package does not
import it, so pure-Python parts added later stay testable outside Revit.
"""
