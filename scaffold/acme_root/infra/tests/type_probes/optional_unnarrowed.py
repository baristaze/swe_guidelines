"""An optional used before it is narrowed: the plan may be None."""

from acme.infra.buckets import held_to_plan

held_to_plan([], 5).upper()
