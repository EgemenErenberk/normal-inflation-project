"""Exact source identities for the retention-only contract transition."""

# Keep these identities outside incremental_index.py, which hashes its own bytes.
# Each pair is the LF and CRLF version of the same reviewed source.
PHASE_410 = {
    "8e13f5b76c3ff1e604c972f00bd33a439ff83bdc88c1eeb1add8454b6ef042dc",
    "4b2b8fde4e78ad2aabfa2e874f14069f1f93c4cb980ae5b3b58ff50a4f3cc964",
}
DAILY_RETENTION = {
    "0fc4e2b61fe9b90b2b6177ccd81b6cb9dcb6edd74837bd48d5a99ff557029ffe",
    "a783f5d607f1a699895fc751077af1e57d67fee83c388a531b461bf794180dcc",
}
COMPATIBILITY_FIX = {
    "83f0d28446937c9966be0343f051e9db405f0f68cd107c5fe158329bb385bdb3",
    "8725be79a0804df3b7d58aadf0f3825f1c5d39284eb332d404fe0bdf16a0e068",
}


def compatible_retention_config(saved, current):
    name = "incremental_index.py"
    previous_inputs = saved.get("input_contract", {})
    previous = previous_inputs.get(name)
    target = current.get("input_contract", {}).get(name)
    if not ((previous in PHASE_410 and target in DAILY_RETENTION)
            or (previous in PHASE_410 | DAILY_RETENTION and target in COMPATIBILITY_FIX)):
        return False
    return saved | {"input_contract": previous_inputs | {name: target}} == current
