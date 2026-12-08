"""Which client certificates are member passports: never accepted on the
Host's in-pod mTLS listeners.

The :8443 front door (server/mtls_frontdoor.py) and the :8444 peer server
(server/peer/peer_server.py) verify a client certificate against the bare
CEIGAS root (ceigas_ca.crt), the only CA file staged into a pod. Under that
root sit two intermediates: the Entity Intermediate, which issues the
certificates pods, the router and operators present here, and the Network
Members Intermediate, which issues member passports (server/bridge/passport.py)
for the network's relays and the member door. A passport chains to the same
root, so it completes either handshake; its CN is then the only thing
standing between it and an identity it does not hold (the router's CN on
:8443, a `domain-<id>-` peer on :8444). Its CN is not a hostname, so no name
constraint on the root looks at it.

So both listeners ask this module first, before they read a CN: a
certificate whose verified chain runs through the members intermediate is
refused. The name is a constant, not an env var: what these doors must refuse
does not vary by deployment. It is the same name the bridge refuses on its
in-cluster door (MEMBER_ISSUER_CNS there).
"""
from __future__ import annotations

import logging

log = logging.getLogger("privatae.member_issuer")

MEMBER_ISSUER_CNS = frozenset({"CEIGAS Network Members Intermediate"})


def _cn(name_rdns) -> str:
    for rdn in name_rdns or ():
        for k, v in rdn:
            if k == "commonName":
                return v
    return ""


def member_issued(ssl_obj) -> bool:
    """True when the peer's certificate was issued under the members
    intermediate: its issuer is that intermediate, or that intermediate is
    anywhere above it in the chain this handshake verified. False with no
    TLS object or no peer certificate (the caller refuses those itself)."""
    if ssl_obj is None:
        return False
    try:
        leaf = ssl_obj.getpeercert() or {}
    except Exception:
        leaf = {}
    if _cn(leaf.get("issuer")) in MEMBER_ISSUER_CNS:
        return True
    # The verified chain covers an intermediate below the members one, if the
    # members intermediate is ever allowed to sign one. Python 3.13 and later.
    get_chain = getattr(ssl_obj, "get_verified_chain", None)
    if get_chain is None:
        return False
    try:
        chain = get_chain() or []
    except Exception as e:
        log.debug("verified chain unreadable: %s", e)
        return False
    for cert in chain:
        try:
            info = cert.get_info()
        except Exception:
            continue
        if _cn(info.get("subject")) in MEMBER_ISSUER_CNS or _cn(info.get("issuer")) in MEMBER_ISSUER_CNS:
            return True
    return False
