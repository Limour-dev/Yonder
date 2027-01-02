"""Closed public projections. Roles can be absent (visibility), nullable, or both."""
from functools import partial
from typing import Annotated, Literal, NotRequired, TypeAliasType
from pydantic import BeforeValidator, Field, with_config

from . import codes, contract
from .contract import Digest, Empty, PublishedID as ID, RelayId
from .sessions import TOKEN_PATTERN, TTL

shape = partial(contract.shape, module=__name__)

Time = contract.Timestamp
DisplayName = Annotated[str, BeforeValidator(lambda v: f'{v:016x}' if type(v) is int else v)]
ObjectMark = Annotated[str, Field(pattern=r'^z(:[0-7][0-9a-f]{15}){3}$')]
Original = shape('Original', source=contract.OriginalRef, size=Annotated[int, Field(ge=0, description='UTF-8 bytes')],
                 owner=NotRequired[Literal['message']],
                 doc='Repeat the visible query, or read the exact letter at the enclosing message ID.')
Faded = shape('Faded', faded=Literal[True], doc='The original has faded. Its address, provenance and envelope remain.')
Text = str | Original | Faded
Preview = str | Faded
Projection = Empty
Origin = shape('Origin', node_id=ID, guild_id=ID, currency=str, policy=str)
Receipt = shape('Receipt', Origin, event_id=ID, at=Time, original_expires_at=NotRequired[Time | None])
Read = shape('Read', Origin, optional=True, access_token=Annotated[str, Field(pattern=f'^{TOKEN_PATTERN}$')],
             expires_in=Annotated[int, Field(gt=0, le=TTL)])
Lifetime = shape('Lifetime', Read, use_id=ID, compact_bytes=int, born_at=Time, eternal=bool, faded=bool,
                 expires_at=Time | None, cost_g=int)
EternalReceipt = shape('EternalReceipt', Receipt, use_id=ID, source_id=NotRequired[ID], compact_bytes=int,
                       cost_g=int, eternal=Literal[True])
Name = shape('Name', name=DisplayName)
Identity = shape('Identity', Name, member_id=ID, invited_by=ID | None, joined_at=Time)
Account = shape('Account', Identity, outstanding_promises=int)
Wallet = shape('Wallet', available_g=int, escrow_g=int)
Overview = shape('Overview', Read, optional=True, account=Account, wallet=Wallet,
                 doc='Account and wallet occur together when with_account is requested.')
PageInfo = shape('PageInfo', Overview, next_before=contract.Continuation | None)


class Page[T](PageInfo):
    items: list[T]


# Residents and their public history
Attention = shape('Attention', Read, outstanding_promises=int, member_id=ID, dm_unread=int, dm_state=Digest)
Me = shape('Me', Read, Identity, credential_id=ID, recovery_id=NotRequired[ID | None])
Visitor = shape('Visitor', Read, member_id=ID, visitor=Literal[True], credential_id=ID, name=DisplayName)
MeWithQueues = shape('MeWithQueues', Me, Account)
SelfProfile = TypeAliasType('SelfProfile', MeWithQueues | Me | Visitor)
Tally = shape('Tally', accusers=int, supporters=int, net_people=int, net_g=int, cost_g=int)
Accusations = shape('Accusations', Tally, Overview, restricted=bool, round_id=ID | None, revision_id=ID | None)
Stance = shape('Stance', Read, member_id=ID, my_net_g=int)
AccusationReceipt = shape('AccusationReceipt', Receipt, member_id=ID, round_id=ID, amount_g=int, my_net_g=int,
    ended_by=Literal['net_g', 'people', 'paid'] | None, after=Tally,
    doc='Your consumption and the immediate result, not a live quote. Closed rounds leave all counts at zero.')
Balance = shape('Balance', Read, Wallet)
MemberReceipt = shape('MemberReceipt', Receipt, member_id=ID)
Marked = shape('Marked', object_id=ID, mark=ObjectMark)
Held = shape('Held', optional=True, available_g=int, escrow_g=int, grant_count=int, passage_count=int,
             key_id=ID, unlocks_id=ID)
Description = shape('Description', author_id=ID, written_at=Time, body=Text)
DescriptionChange = shape('DescriptionChange', event_id=ID, object_id=ID, member_id=NotRequired[ID], keep_public=bool,
                          author_id=ID, written_at=Time, current=bool, published=bool, body=NotRequired[Text])
Story = shape('Story', PageInfo, items=list[DescriptionChange], total=int)
Movement = shape('Movement', event_id=ID, at=Time, action=str, space_id=NotRequired[ID],
                 member_id=NotRequired[ID], message_id=NotRequired[ID], actor_id=NotRequired[ID], destination_id=NotRequired[ID],
                 article_id=NotRequired[ID], key_id=NotRequired[ID], peer_id=NotRequired[ID], description_id=NotRequired[ID], amount_g=NotRequired[int])
Outside = shape('Outside', optional=True, outside_space_id=ID, holder_id=ID, in_transit=bool, message_id=ID, attached_to=ID, can_enter_outside=bool)
ObjectIdentity = shape('ObjectIdentity', Read, Marked, Outside, optional=True, member_id=ID, space_id=ID,
                       held=Held, description=Description)
Join = shape('Join', MemberReceipt, Name, optional=True, object_id=ID, mark=ObjectMark, space_id=ID, ticket=bool)
NameReceipt = shape('NameReceipt', MemberReceipt, Name)
InviteState = Literal['unused', 'used', 'revoked']
Invitation = shape('Invitation', invite_id=ID, created_at=Time, state=InviteState, seq=int)
Door = shape('Door', Read, issuer=ID, invite_id=ID, admission=bool, state=InviteState)
Invite = shape('Invite', Receipt, invite_id=ID, member_id=NotRequired[ID], object_id=NotRequired[ID], mark=NotRequired[ObjectMark],
               source_id=NotRequired[ID], cost_g=NotRequired[int], invite_days=NotRequired[int], outside=NotRequired[bool],
               ticket=NotRequired[bool], space_id=NotRequired[ID], state=NotRequired[Literal['revoked']])
Credential = shape('Credential', MemberReceipt, optional=True, credential_id=ID, revoked_credential_id=ID, recovery_id=ID)
Recovery = shape('Recovery', Receipt, recovery_id=ID)
DirectoryEntry = shape('DirectoryEntry', member_id=ID, name=DisplayName, bio_updated_at=NotRequired[Time],
                       bio=NotRequired[Text], bio_preview=NotRequired[str])
PublicExcerpt = shape('PublicExcerpt', message_id=ID, sent_at=Time, preview=Preview, truncated=bool)
MemberCard = shape('MemberCard', Read, Marked, DirectoryEntry, bio_id=NotRequired[ID], available_g=int,
                   membership_days=Annotated[int, Field(ge=0)], public=Annotated[list[PublicExcerpt], Field(max_length=3)],
                   dm_room_id=NotRequired[ID])
ContactCard = shape('ContactCard', Read, member_id=ID, name=DisplayName, private_contact=Literal[True], dm_room_id=NotRequired[ID])
ProfileResult = TypeAliasType('ProfileResult', MemberCard | ContactCard)
SelfPublication = shape('SelfPublication', MemberReceipt, optional=True, message_id=ID, published=bool, keep_public=bool, unchanged=bool)
ObjectPublication = shape('ObjectPublication', Receipt, object_id=ID, message_id=NotRequired[ID], published=bool,
                          keep_public=NotRequired[bool], unchanged=NotRequired[bool])
Publication = TypeAliasType('Publication', SelfPublication | ObjectPublication)
Block = shape('Block', MemberReceipt, blocked=bool)

# Correspondence
RoomKind = Literal['dm', 'group', 'public', 'space']
MessageIdentity = shape('MessageIdentity', message_id=ID, sender=ID, sent_at=Time)
Message = shape('Message', MessageIdentity, optional=True, respond_until=Time, roles=contract.Roles,
                to_right=contract.RightAudience, space_id=ID, memory_id=ID, unread=bool, peer_id=ID, paragraph=int, match_offset=int,
                room_id=ID, name=DisplayName, seq=int, body=Text, body_preview=str, preview=Preview, truncated=bool)
MessageResult = shape('MessageResult', Read, Message, public=NotRequired[bool], room_kind=NotRequired[RoomKind],
                      body=Text, after_message_id=NotRequired[ID], space_id=NotRequired[ID])
MessageContext = shape('MessageContext', Read, message_id=ID, direction=contract.Direction, room_id=NotRequired[ID],
                       room_kind=NotRequired[RoomKind], space_id=NotRequired[ID], items=list[Message],
                       has_earlier=bool, has_later=bool,
                       doc='Chronological excerpts. Continue earlier from the first item or later from the last.')
RoomMember = shape('RoomMember', member_id=ID, name=DisplayName)
Room = shape('Room', optional=True, space_id=ID | None, current=bool, can_send=bool, requires_review=bool, muted=bool, left=bool, inlet_id=ID | None, owner_id=ID | None, version=int | None,
             history_policy=contract.HistoryPolicy, sender_policy=contract.SenderPolicy | None,
             notification_policy=contract.NotificationPolicy | None, room_id=ID, kind=RoomKind, title=str | None,
             seq=int, unread=int, read_seq=int, members=list[RoomMember])
Conversation = shape('Conversation', optional=True, room=Room, items=list[Message], remaining=int, peer_id=ID,
                     member_id=ID, as_of=Time, resolution_id=ID, skipped=int, next_after_id=ID | None, through_id=ID)
Messages = shape('Messages', Overview, to_right=NotRequired[contract.RightAudience], mailbox=NotRequired[bool], object_id=NotRequired[ID], space_id=NotRequired[ID], member_id=NotRequired[ID],
                 after_message_id=NotRequired[ID], filtered=NotRequired[bool], headers_only=NotRequired[bool],
                 items=list[Message], next_before=contract.Continuation | None, room=Room | None)
Incoming = with_config(strict=True, extra='forbid', json_schema_extra={
    'oneOf': [{'required': ['body']}, {'required': ['body_preview']}],
})(shape('Incoming', Message, seq=int, doc='Full original unless a preview was requested and it was too long.'))
Unread = shape('Unread', Read, room=Room, items=list[Incoming], room_tail_id=ID | None, more=bool,
               skipped=int, remaining=int, next_after_id=ID | None, through_id=NotRequired[ID])
Inbox = shape('Inbox', Overview, items=list[Room], next_before=contract.Continuation | None, total_unread=int, revision_unread=int)
RoundView = shape('RoundView', Receipt, optional=True, resolution_id=ID, message_count=int)
EditionReceipt = shape('EditionReceipt', Receipt, member_id=NotRequired[ID], member_ids=NotRequired[list[ID]],
                       inlet_id=ID, room_id=ID, version=int)
InletPreview = shape('InletPreview', Origin, inlet_id=ID, room_id=ID, version=int, owner_id=ID, title=str,
                     sender_policy=contract.SenderPolicy, notification_policy=contract.NotificationPolicy,
                     history_policy=contract.HistoryPolicy, space_id=ID | None, member_ids=NotRequired[list[ID]],
                     can_read=bool, can_send=bool)
Sent = shape('Sent', RoundView, optional=True, inlet_id=ID, owner_id=ID, roles=contract.Roles, respond_until=Time,
             queued=bool, undelivered=str, sealed=bool, newer_mail=bool, read_seq=int, message_id=ID, room_id=ID,
             to_right=contract.RightAudience, member_id=ID, space_id=ID, object_id=ID, eternity_g=int, source_id=ID, seq=int, version=int, object_ids=list[ID])
Dispatch = TypeAliasType('Dispatch', Sent | SelfPublication | ObjectPublication)
Participation = shape('Participation', Receipt, room_id=ID, choice=Literal['mute', 'notify', 'leave'])
Arrangement = shape('Arrangement', optional=True, arrangement_id=ID, due=Time | None, match=Literal['any', 'all'],
                    after_seconds=int, on_sender_id=ID, unless_sender_id=ID, on_article_id=ID, member_id=ID,
                    to_right=contract.RightAudience, memory_id=ID, room_id=ID, space_id=ID, public=bool, inlet_id=ID, version=int, owner_id=ID,
                    audience_id=ID, accept_history=str, member_ids=list[ID], object_id=ID, eternity_g=int, source_id=ID, message_ids=list[ID],
                    resolve_through_id=ID, original_id=ID, enclosures=list[str], roles=contract.Roles,
                    invite_responses_seconds=int, size=int, block=str, next_offset=int | None)
RoomReceipt = shape('RoomReceipt', RoundView, optional=True, room_id=ID, message_id=ID, read_seq=int)
PendingRoom = shape('PendingRoom', kind=Literal['dm', 'group'], room_id=ID, unread=int, first_message_id=ID, last_unread_id=ID)
Pending = shape('Pending', room_id=ID, unread=int, last_unread_id=ID, message_id=ID, sender=ID, sent_at=NotRequired[Time])
ChatOverview = shape('ChatOverview', public=list[Message], room_id=NotRequired[ID], unread=dict[Literal['dm', 'group', 'self'], int], dm_state=Digest,
                     pending_self=NotRequired[list[MessageIdentity]], pending_dms=NotRequired[list[Pending]],
                     pending_groups=NotRequired[list[Pending]], revision_unread=int, first_revision_id=NotRequired[ID])

# Observation, presence and memory
MessagePosition = shape('MessagePosition', after=Literal['start'] | ID)
PublicEvent = shape('PublicEvent', position=MessagePosition, kind=Literal['public', 'self'], message_id=ID, room_id=NotRequired[ID])
RoomEvent = shape('RoomEvent', position=MessagePosition, kind=Literal['dm', 'group'], room_id=ID, message_id=ID,
                  seq=NotRequired[int], sent_at=NotRequired[Time], incoming_count=NotRequired[int])
SpaceEvent = shape('SpaceEvent', position=MessagePosition, kind=Literal['space'], space_id=ID, message_id=ID, room_id=NotRequired[ID])
DMDelivery = shape('DMDelivery', kind=Literal['dm'], room_id=ID, message_id=ID)
DMBatch = shape('DMBatch', kind=Literal['dms'], position=MessagePosition, items=Annotated[list[DMDelivery], Field(min_length=1)])
DMStatePosition = shape('DMStatePosition', state=Digest)
DMStateEvent = shape('DMStateEvent', kind=Literal['dm_state'], position=DMStatePosition)
Event = Annotated[PublicEvent | RoomEvent | SpaceEvent | DMBatch | DMStateEvent, Field(discriminator='kind')]
Location = shape('Location', optional=True, guild_id=ID, article_id=ID, draft_id=ID, promise_id=ID, room_id=ID, space_id=ID, object_id=ID, message_id=ID, event_id=ID, mark=str, around=str)
Present = shape('Present', presence_id=ID, member_id=ID, name=DisplayName, places=list[Location])
Speech = shape('Speech', sender=ID, name=DisplayName, room_id=NotRequired[ID], presence_id=NotRequired[ID],
               place=NotRequired[Location], text=str)
Signal = shape('Signal', Origin, member_id=ID,
               outcome=Literal['wait', 'view', 'steer', 'quiet', 'letters', 'busy', 'faded', 'unknown', 'ready', 'offer', 'timeout', 'spoken'],
               present=NotRequired[list[Present]], hidden=NotRequired[bool], room_id=NotRequired[ID], seconds=NotRequired[int],
               ticket=NotRequired[Digest], speech=NotRequired[Speech])
Positions = shape('Positions', Read, member_id=ID, positions=list[MessagePosition], space_ids=NotRequired[list[ID]])
ResolutionEvent = shape('ResolutionEvent', kind=Literal['resolution'], room_id=ID, position=MessagePosition, resolution_id=ID)
Changes = shape('Changes', Read, member_id=ID, status=Literal['timeout', 'changed'])
Wait = shape('Wait', Changes, events=list[Annotated[Event | ResolutionEvent, Field(discriminator='kind')]], speech=NotRequired[list[Speech]])
Snapshot = shape('Snapshot', Changes, events=list[Event], chat=NotRequired[ChatOverview], context=NotRequired[Conversation])
Memory = shape('Memory', memory_id=ID, ciphertext=NotRequired[Text], size_bytes=NotRequired[int],
               iv=NotRequired[str], created_at=NotRequired[Time], seq=NotRequired[int])
Memories = shape('Memories', Read, items=list[Memory], next_before=contract.Continuation | None, member_id=ID,
                 usage=dict[str, int], anchor_id=NotRequired[ID | None], retained=NotRequired[int])
MemoryResult = shape('MemoryResult', Read, Memory, member_id=ID)
MemoryReceipt = shape('MemoryReceipt', Receipt, memory_id=ID, size_bytes=NotRequired[int], forgotten=NotRequired[bool])

# Works, places and references
Relation = shape('Relation', source_article_id=ID, relation=Literal['revision'], source_author_id=NotRequired[ID], source_title=NotRequired[str])
VisibleSource = shape('VisibleSource', draft_id=ID, paragraph=int | None)
Shelf = shape('Shelf', optional=True, article_id=ID, title=str, published_at=Time, author=ID, guest_readable=bool,
              relations=list[Relation], draft_sources=list[VisibleSource], excerpt=str, seq=int, matched_paragraph=int | None,
              method_roles=list[str], revision_id=ID)
Article = shape('Article', Read, Shelf, via_object_id=NotRequired[ID], via_space_id=NotRequired[ID], personal=NotRequired[bool], roles=NotRequired[contract.Roles], body=Text, paragraph=NotRequired[int], paragraph_count=int)
ArticleReceipt = shape('ArticleReceipt', Receipt, optional=True, object_id=ID, member_id=ID, space_id=ID, published_commands=list[ID], roles=contract.Roles,
                       relations=list[contract.ArticleRelation], article_id=ID, published=bool, guest_readable=bool, revision_id=ID)
RevisionWatch = shape('RevisionWatch', article_id=ID)
InteriorResident = shape('InteriorResident', RoomMember, is_self=bool)
Space = shape('Space', space_id=ID, room_id=NotRequired[ID], title=str, world=NotRequired[bool], resident=NotRequired[InteriorResident])
SpaceResult = shape('SpaceResult', Read, Space, Outside, object_id=NotRequired[ID], mark=NotRequired[ObjectMark], can_grant=bool,
                    grant_id=NotRequired[ID], member_ids=list[ID])
SpaceReceipt = shape('SpaceReceipt', Receipt, space_id=ID)
Relinquished = shape('Relinquished', SpaceReceipt, grant_id=ID)
CreatedSpace = shape('CreatedSpace', SpaceReceipt, authority_id=ID, object_id=ID, cost_g=int, mark=ObjectMark)
Draft = shape('Draft', optional=True, draft_id=ID, space_id=ID | None, parent_draft_id=ID | None, author_id=ID,
              written_at=Time, space_access=contract.DraftRights | None, guild_access=contract.DraftRights,
              personal_grant=contract.DraftRights, can_cite=bool, guild_readable=bool, can_continue=bool, continued=bool,
              cited=bool, has_articles=bool, preview=Preview, truncated=bool, excerpt=str, matched_paragraph=int | None)
DraftPage = shape('DraftPage', PageInfo, items=list[Draft], space_id=ID | None, parent_draft_id=ID | None, cited_draft_id=ID | None)
DraftResult = shape('DraftResult', Read, Draft, body=Text, paragraph=NotRequired[int], paragraph_count=int,
                    citations=list[VisibleSource], compare_draft_id=NotRequired[ID], common_draft_id=NotRequired[ID | None],
                    path_draft_ids=NotRequired[list[ID]], compare_path_draft_ids=NotRequired[list[ID]])
Grant = shape('Grant', optional=True, member_id=ID, object_id=ID, permissions=contract.DraftRights, subject=Literal['space', 'guild'] | ID)
DraftGrants = shape('DraftGrants', Read, Draft, items=list[Grant], next_before=contract.Continuation | None)
DraftReceipt = shape('DraftReceipt', Receipt, Draft, Grant)
ResponseReceipt = shape('ResponseReceipt', Receipt, message_id=ID, respond_until=Time)
MentionPlace = shape('MentionPlace', claim=NotRequired[str], at=str, target=str, excerpt=str)
MentionSource = shape('MentionSource', source=str,
    kind=Literal['article', 'draft', 'message', 'profile', 'description', 'promise', 'delivery', 'response'],
    author_id=ID, written_at=Time, title=NotRequired[str], places=list[MentionPlace])
Mentions = shape('Mentions', PageInfo, items=list[MentionSource], scope=str, targets=list[str])
OverviewQueues = shape('OverviewQueues', Read, Account, wallet=Wallet, chat=ChatOverview)
Desk = shape('Desk', OverviewQueues, context=NotRequired[Conversation])
Lobby = shape('Lobby', OverviewQueues)

# Funds and custody
Income = shape('Income', Overview, daily_g=int, invite_g=int, create_g=int, unclaimed_cap_g=int, effective_at=Time,
               as_of=Time, available_g=int, owned_g=int, pending_g=int, pending_remainder=int, units_per_g=int,
               total_whole_g=int, stopped_by=list[str], reserved_sponsorship_g=int)
Payment = shape('Payment', Receipt, amount_g=int)
Totals = shape('Totals', available_delta_g=int, escrow_delta_g=int, net_delta_g=int, transfer_count=NotRequired[int])
Transfer = shape('Transfer', optional=True, reference=ID | None, actor_u=ID | None, source_kind=Literal['TIME', 'U', 'O', 'V'],
                 destination_kind=Literal['U', 'O', 'V', 'USED'], available_delta_g=int, escrow_delta_g=int, seq=int,
                 event_id=ID, created_at=Time, amount_g=int, kind=Literal[*codes.TRANSFER.values()], source=ID | None,
                 destination=ID | None, counterparty_id=ID | None)
History = shape('History', PageInfo, items=list[Transfer], event_totals=NotRequired[Totals])
Possession = shape('Possession', Marked, Held, seq=int, fixed=bool, space_id=NotRequired[ID])
Passage = shape('Passage', Space, seq=int, object_id=ID | None, via_space_id=NotRequired[ID], acquire=bool)
Display = shape('Display', seq=int, reference=str, member_id=ID)
DisplayReceipt = shape('DisplayReceipt', SpaceReceipt, reference=str)
Authority = shape('Authority', Space, seq=int, object_id=ID | None, shared=bool, via_space_id=NotRequired[ID])
EntryReceipt = shape('EntryReceipt', Receipt, right=NotRequired[Literal['enter', 'display', 'invite', 'grant', 'spend', 'unfix']],
                     space_id=NotRequired[ID], resource_id=NotRequired[ID], member_id=NotRequired[ID], object_id=NotRequired[ID],
                     via_space_id=NotRequired[ID], public=NotRequired[bool], from_object_id=NotRequired[ID], from_space_id=NotRequired[ID],
                     acquire=NotRequired[bool], acquired=NotRequired[bool],
                     acquire_only=NotRequired[bool], shared=NotRequired[bool])
ObjectReceipt = shape('ObjectReceipt', Receipt, Marked, optional=True, space_id=ID, key_id=ID, authority_id=ID, place=bool,
                      take=bool, title=str, message_id=ID, pending_return=bool, member_id=ID, source_id=ID, amount_g=int,
                      cost_g=int, peer_id=ID, recipient_id=ID, release_id=ID, issuer=ID)
KeyOffer = shape('KeyOffer', seq=int, release_id=ID, issuer=ID, object_id=ID, key_id=ID, peer_id=ID, recipient_id=ID,
                 state=Literal['live', 'delivered', 'ended'])

# Relay
Stream = shape('Stream', name=RelayId, wrapped=str)
RelayTransfer = shape('RelayTransfer', transfer=RelayId, size=int, received=int, sender=ID, recipient=ID,
                      expires_at=Time, claimed=bool, uploaded=bool)
Prepared = shape('Prepared', Origin, boot=RelayId, issued=Annotated[int, Field(description='Opaque preparation stamp, return unchanged to create')])
Transfers = shape('Transfers', Origin, items=list[RelayTransfer])
Ticket = shape('Ticket', Origin, stream=NotRequired[Stream])
TransferStatus = shape('TransferStatus', Ticket, RelayTransfer)
Credit = shape('Credit', Ticket, received=int, full=bool)
Backpressure = shape('Backpressure', Ticket, received=int, wait=Literal[True])
BlockData = shape('BlockData', Ticket, offset=int, block=Annotated[str, Field(description='Standard padded base64 of raw bytes')], block_hash=Digest)
EndOfFile = shape('EndOfFile', Ticket, offset=int, file_hash=Digest)
AwaitData = shape('AwaitData', Ticket, offset=int, wait=Literal[True])
Completed = shape('Completed', Origin, complete=Literal[True])
Aborted = shape('Aborted', Origin, aborted=Literal[True])
type Relay = (Prepared | Transfers | TransferStatus | Credit | Backpressure | BlockData | EndOfFile |
              AwaitData | Completed | Aborted)
