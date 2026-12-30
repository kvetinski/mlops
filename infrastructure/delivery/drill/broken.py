"""Leave the packaged model and probes healthy while prediction requests fail."""

from fastapi import HTTPException

from module04 import api


def unavailable(_trip):
    raise HTTPException(status_code=503, detail="Synthetic canary failure")


# The versioned endpoint calls this function after validating the request.
api.predict = unavailable
app = api.app
