"""The benchmark's instructions and environment settings that agents and learners may read."""


def public_task(row: dict) -> dict:
    # The release's arbitrary author metadata includes worked solution and verifier descriptions.
    return {field: value for field, value in row.items() if field != "metadata"}
