"""Public contract, payment rights and dispute evidence."""
from typing import Literal, NotRequired

from .contract import Empty, PublishedID as ID, Timestamp


class Official(Empty):
    budget_id: ID
    title: str
    reviewer_id: ID
    authorizer_id: ID


class Beneficiary(Empty):
    beneficiary_kind: Literal['guild', 'member']
    beneficiary_id: ID


class LicenseRule(Beneficiary):
    rule: Literal['paid-delivery-v1']
    rights: Literal['nonexclusive_use']
    before_payment: Literal['verification_and_evidence_only']
    full_performance: Literal['whole_delivery']
    settlement_or_partial: Literal['listed_items_only']
    publication_and_sublicense: Literal[False]


class Grant(Empty):
    beneficiary_id: ID
    rights: Literal['nonexclusive_use']
    event_id: ID
    effective_at: Timestamp


class BountyGrant(Grant):
    entry_id: ID
    basis: Literal['bounty_pay']


class License(Grant, Beneficiary):
    task_id: ID
    version: int
    attempt_id: ID
    scope: Literal['whole_delivery', 'listed_items_only']
    license_items: list[str]
    basis: Literal['accept', 'settle', 'award-dispute']


class Cancellation(Empty):
    who: Literal['publisher']
    when: Literal['open_before_open_until']
    expiry: Literal['automatic']
    no_reopen: Literal['refund_all_including_deposit']
    refund: Literal['full_by_source']


class Abandon(Empty):
    when: Literal['working_before_deadline']
    requires: Literal['nonblank_text']
    visibility: Literal['publisher_and_attempt_worker']
    refund: Literal['return_deposit_without_fault']


class Extension(Empty):
    when: Literal['working_before_deadline']
    period: Literal['append_agreed_seconds_to_deadline']
    release: Literal['other_party_confirms_latest_offer_id_and_seconds']


class Subcontract(Empty):
    when: Literal['working_before_deadline']
    who: Literal['attempt_worker']
    funding: Literal['worker_wallet']
    link_visibility: Literal['members']
    settlement: Literal['independent']
    parent_responsibility: Literal['unchanged']


class Dispute(Empty):
    max_publisher_refund_g: int
    allocation_rule: Literal['dispute-sources-v1']
    fallback_refund_g: int
    when: Literal['submitted_before_review_until']
    who: Literal['either_party']
    requires: Literal['nonblank_plaintext']
    visibility: Literal['parties_and_pending_jurors_on_escalation']
    release: Literal['other_party_confirms_latest_offer_id_refund_and_ordered_license_items']
    worker: Literal['remaining_initial_and_deposit']
    extras: Literal['pay_only_on_full_performance_award_else_return_by_source']
    no_agreement: Literal['return_by_source_unless_awarded']
    fallback_seconds: int


class ArbitrationRule(Empty):
    draw: Literal['volunteer-pool-v1']
    appeal_seconds: int
    vote: Literal['whole-delivery-v1']
    when: Literal['automatic_on_dispute_or_review_expiry']
    consent: Literal['volunteers_at_draw']
    evidence: Literal['plaintext_submission_objection_and_on_appeal_appeal_reason']
    recusal: Literal['any_pending_seat']
    majority: Literal['two_matching_performance_initial_pay_ordered_license_items_liability']
    extras: Literal['full_performance_only']
    liability: Literal['intentional_false_delivery_only_on_rejection_no_deduction']
    appeal: Literal['either_party_once_after_first_majority_split_or_expiry_before_deadline']
    disclosure: Literal['ballots_to_parties_after_each_decision_or_split']
    release: Literal['auto_unappealed_majority_at_appeal_until_or_immediate_new_panel_majority']
    initial: Literal['fallback_seconds_from_dispute_or_review_until']
    no_majority: Literal['refund_at_appeal_until_unless_appealed_or_settled']
    on_appeal: Literal['fallback_seconds_from_appeal_uphold_initial_unless_new_majority']
    replacement: Literal['redraw_on_recusal']
    shortage: Literal['no_partial_panel']
    conflicts: Literal['entire_task_tree']
    signing: Literal['shortage_allowed_completed_work_may_go_unpaid']


class Verdict(Empty):
    performance: Literal['full', 'partial', 'rejected']
    initial_paid_g: int
    license_items: list[str]
    liability: Literal['none', 'intentional_false']


class Departure(Empty):
    attempt_id: ID
    case_id: ID
    event_id: ID
    juror: ID
    successor: ID | None
    created_at: Timestamp


class Allocation(Empty):
    publisher_refund_g: int
    worker_reward_g: int
    deposit_g: int
    extras_refund_g: NotRequired[int]


class Timer(Allocation):
    release_at: Timestamp
    basis: Literal['fallback', 'arbitrated']
    due: bool


class Offer(Allocation):
    event_id: ID
    after_id: ID | None
    actor: ID
    created_at: Timestamp
    license_items: list[str]


class Closing(Empty):
    state: Literal['accepted', 'arbitrated', 'fallback', 'settled', 'cancelled']
    closed_at: Timestamp
    closing_event_id: ID
    worker_reward_g: int
    funding_event_id: NotRequired[ID]
    publisher_funding_g: NotRequired[int]
    publisher_refund_g: NotRequired[int]
    publisher_spent_g: NotRequired[int]
    deposit_returned_g: NotRequired[int]
    initial_refund_to: NotRequired[Literal['publisher', 'budget', 'fund']]
    initial_refund_g: NotRequired[int]
    budget_id: NotRequired[ID]
    sponsored_g: NotRequired[int]


class NextExtension(Empty):
    after_id: ID
    max_seconds: int
    offer_id: NotRequired[ID]
    proposer_id: NotRequired[ID]
    extension_seconds: NotRequired[int]
    deadline_at: NotRequired[Timestamp]
