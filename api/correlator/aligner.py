"""Sequence-based request aligner across two parsed HAR sessions."""

from difflib import SequenceMatcher

from api.correlator.models import AlignedPair, ParsedRequest


def _request_signature(req: ParsedRequest) -> str:
    return f"{req.method.upper()} {req.normalized_path}"


def align_requests(
    har1_requests: list[ParsedRequest],
    har2_requests: list[ParsedRequest],
) -> list[AlignedPair]:
    """Align requests across HAR 1 and HAR 2 by order, HTTP method, and normalized path."""
    sigs1 = [_request_signature(r) for r in har1_requests]
    sigs2 = [_request_signature(r) for r in har2_requests]

    matcher = SequenceMatcher(a=sigs1, b=sigs2, autojunk=False)
    aligned: list[AlignedPair] = []

    for tag, i1, i2, j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1):
                aligned.append(
                    AlignedPair(
                        aligned_index=len(aligned),
                        req1=har1_requests[i1 + offset],
                        req2=har2_requests[j1 + offset],
                    )
                )
    return aligned
