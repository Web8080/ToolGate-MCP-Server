# Author: Victor Ibhafidon
# Date: 29 December 2026
# Purpose: Registry of the five backend MCP servers.
# Connections: gateway discovery and registry sync import all_backends from here.

from __future__ import annotations

from toolgate.backends.base import BackendServer
from toolgate.backends.billing import BillingServer
from toolgate.backends.crm import CrmServer
from toolgate.backends.documents import DocumentsServer
from toolgate.backends.operations import OperationsServer
from toolgate.backends.support import SupportServer

__all__ = ["BackendServer", "BillingServer", "CrmServer", "DocumentsServer",
           "OperationsServer", "SupportServer", "all_backends"]


def all_backends() -> list[BackendServer]:
    return [CrmServer(), BillingServer(), SupportServer(), DocumentsServer(), OperationsServer()]
