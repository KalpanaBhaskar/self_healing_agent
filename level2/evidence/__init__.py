"""Person 2 module: Evidence & impact (level2/evidence/).

Entry point: ``analyze(ctx)`` consumes the Person 1 context object and
returns the contracted impact object. ``analyze_detailed(ctx)`` additionally
returns the dependency graph, injection/redaction flags and missing-evidence
list for tests and handoff documentation.
"""

from .core import analyze, analyze_detailed

__all__ = ["analyze", "analyze_detailed"]
