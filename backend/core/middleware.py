from django.db import connection

from .tenancy import set_db_tenant


class TenantDBContextMiddleware:
    """Clear the row-level-security tenant setting around every request (connections are reused)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if getattr(connection, "tenant_context_set", False):
            set_db_tenant(None)
        try:
            return self.get_response(request)
        finally:
            if getattr(connection, "tenant_context_set", False):
                set_db_tenant(None)
