"""Jira Server REST API v2 facade for the Redmine REST API."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("jira-redmine-proxy")
except PackageNotFoundError:  # source tree without installation
    __version__ = "0.0.0"
