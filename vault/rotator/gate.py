from vault.entitlements import load_entitlements

UPSELL_URL = "https://powercore.app/products/view/?slug=rotator"


def rotator_owned() -> bool:
    """Vincent's multi-key engine (Auto / Fixed / sticky / favorites) is free in PowerCore Starter.

    Paid Rotator surfaces (OpenAI-compatible shim, MCP server, stats, probes) are add-ons
    installed from the Products tab; they are not part of this build.
    """
    return True


def entitlement_probe() -> dict:
    snap = load_entitlements()
    return {
        "owned": True,
        "suite_upsell_url": UPSELL_URL,
        "owned_products": snap.list_owned(),
    }
