import secrets
from protocol import MsgType

#MIGHT NEED TO BE IN PROTOCL.PY PERO ILL PUT IT HERE NLNG
from enum import Enum


class ErrorCode(str, Enum):
    COMMITMENT_MISMATCH = "COMMITMENT_MISMATCH"
    RING_MISMATCH = "RING_MISMATCH"
    AGE_MISMATCH = "AGE_MISMATCH"
    SCORE_MISMATCH = "SCORE_MISMATCH"
    MALFORMED_MESSAGE = "MALFORMED_MESSAGE"
    OUT_OF_PHASE = "OUT_OF_PHASE"
    TIMEOUT = "TIMEOUT"

def report_error(node, code, offending_peer, detail, incident_id=None):

    # Construct the required ERROR payload.
    error_message = {
        "code": code.value,
        "offending_peer": offending_peer,
        "detail": detail
    }

    # incident_id is required only for
    # RESOURCE_TRADING-related TIMEOUT errors.
    if incident_id is not None:
        error_message["incident_id"] = incident_id

    # Broadcast the ERROR message to other peers.
    node.broadcast(MsgType.ERROR, error_message)
