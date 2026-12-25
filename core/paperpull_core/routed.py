"""Sending on a browser request that a guard has already allowed.

This lives apart from redirects, whose own client only ever asks with GET,
because sending a routed request on uses route.fetch with whatever method
the page used. A caller allows the request first, by its method, host and
path, and only then hands it here.
"""

import logging

log = logging.getLogger("paperpull.routed")


def forward_once(route) -> None:
    """Send a browser request the caller has already allowed. Playwright
    routes only the first request, so the browser gets the server's own
    answer only if it cannot send the browser on to another address."""
    try:
        response = route.fetch(max_redirects=0)
    except Exception:
        log.info("A routed request could not be sent")
        route.abort()
        return
    try:
        if 300 <= response.status < 400:
            log.info("Stopped a redirect from a routed request")
            route.abort()
        else:
            route.fulfill(response=response)
    finally:
        response.dispose()
