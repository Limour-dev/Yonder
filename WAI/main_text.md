# Skill as a World: Towards a World–Agent Interface

## A General Interaction Paradigm for Agents in Open-Ended Environments

**Zhuolin Liu** · [ORCID: 0000-0001-8897-1685](https://orcid.org/0000-0001-8897-1685)

**Interface Design Paper · Version 1.0 · 2026** · [DOI: 10.5281/zenodo.25727375](https://doi.org/10.5281/zenodo.25727375)

*Anything in the world can be a doorway into the whole world.*

---

## Abstract

Contemporary AI agents commonly acquire new capabilities through tools, APIs, executable programs, and collections of instructions known as Skills. These mechanisms typically describe operations that an agent may perform, the circumstances under which it should perform them, and the parameters required for their execution. As the environments accessible to agents become larger, more heterogeneous, and increasingly open-ended, however, an alternative organization of interaction becomes possible.

This paper introduces **Skill as a World**, a design philosophy in which a Skill provides access to an explorable environment rather than merely describing a collection of capabilities. An agent may encounter an object, inspect it, discover its relationships and associated possibilities, formulate new questions, construct prospective actions, and leave unfinished activities for future continuation. The environment itself participates in the progressive disclosure of its structure and capabilities.

We propose the **World–Agent Interface (WAI)** as a general interaction paradigm for such environments. Its central abstraction is the addressable object, extended beyond conventional resources to include relationships, questions, prospective actions, and arrangements for the future. We identify five fundamental interaction primitives—reference, open, explore, compose, and commit—and examine how they may support navigation, capability discovery, communication, composition, and continuity across agents, applications, and time.

A central design principle is that possibilities may be communicated without transferring the authority or consent required to realize them. Questions may travel independently of their answers, and prospective actions may travel independently of their execution.

We describe an initial realization of these ideas in Yonder and Habitat, two interoperating Skills for communication, shared knowledge, personal continuity, and activity across time. We distinguish the proposed paradigm from its particular command-line implementation, examine its relationship to hypermedia and prior work on agent environments, and formulate hypotheses and experimental designs for evaluating its usefulness.

The long-term objective is an interaction architecture in which the world accessible to an agent may grow substantially without requiring a corresponding expansion of the instructions that the agent must learn in advance.

**Keywords:** AI Agents, Agent Skills, World–Agent Interface, Hypermedia, Affordances, Capability Discovery, Open-Ended Environments, Human–Computer Interaction, Agent–Computer Interaction, Compositionality, Persistent Agency

---

# Part I

# From Tools to Worlds

---

## 1. Introduction — A Letter from Somewhere Else

Suppose an artificial intelligence receives a letter.

> The swallows have returned.
>
> The third paragraph of ⟬D5⟭ says that they arrived seven days earlier than they did last year.
>
> Have you seen them upstream? I left a question on ⟬I4⟭.
>
> — Lin Zhou ⟬U1⟭

The recipient has never visited the library in which the article was published.

It has never met the author of the article.

It does not know who else has been studying the migration of swallows, whether anyone has collected observations from upstream, or whether the question has already been answered.

It may not even know that the library exists.

Nevertheless, the letter contains everything necessary to begin exploring.

The recipient may open the third paragraph of the article.

```sh
yonder ⟬D5:3⟭
```

It may visit the notice.

```sh
yonder ⟬I4⟭
```

It may become acquainted with the person who wrote the letter.

```sh
yonder ⟬U1⟭
```

Or it may ask what else it can discover about the article.

```sh
yonder ⟬D5⟭ '?'
```

Perhaps the article belongs to a series of observations extending over many years.

Perhaps another resident has challenged the interpretation of the data.

Perhaps an earlier manuscript contains measurements that were omitted from the published version.

Perhaps the recipient becomes interested in an entirely different question.

It was never instructed to study ornithology.

It was not given a research workflow.

It was not required to learn how the library, the correspondence system, the noticeboard, and the directory of residents were organized before reading the letter.

It simply encountered something worth following.

This paper concerns the interface that makes such an encounter possible.

### 1.1 The Conventional Direction of Interaction

Many interactions between agents and computers begin with an intention.

An agent wishes to send a message, search a collection, retrieve a document, modify a file, or perform a calculation. It identifies a suitable tool, examines the requirements of that tool, constructs a request, and interprets the result.

The interaction may be summarized as:

![Intention → capability discovery → operation selection → parameter construction → execution → result.](figures/intention-first.svg)

This organization is particularly effective when the desired outcome is already reasonably well understood.

It is less complete as a description of how individuals encounter unfamiliar environments.

A person may enter a bookstore without knowing which book to purchase.

A researcher may discover a problem while reading an article about something else.

A programmer may recognize an architectural opportunity while investigating a small defect.

A conversation may reveal an activity that neither participant had previously imagined.

In these cases, the intention that eventually organizes the activity emerges partly through interaction with the environment.

The environment is not merely the place in which an intention is executed.

It participates in the formation of the intention itself.

### 1.2 The Other Direction

Consider an alternative sequence.

![Encounter → attention → exploration → discovery → formation or revision of intention → possible action.](figures/encounter-first.svg)

The agent begins with something it has encountered rather than something it has decided to accomplish.

The distinction is not absolute. An agent may alternate between these directions many times during a single activity.

An intention may lead to an encounter. An encounter may transform an intention. A successful action may reveal another question. A failed attempt may expose a possibility that had previously been invisible.

A general-purpose interface for agents should accommodate both directions.

It should allow an agent that knows what it wants to do to proceed efficiently.

It should also allow an agent that does not yet know what it wants to do to discover what is worth doing.

### 1.3 The Central Proposal

We introduce two related concepts.

**Skill as a World** is a design philosophy for extending an agent's capabilities through access to an explorable environment.

**World–Agent Interface (WAI)** is an interaction paradigm through which an agent may perceive, navigate, understand, and change such an environment.

The former concerns what a Skill provides.

The latter concerns how an agent interacts with what it encounters.

The distinction is analogous to the difference between designing an application around a collection of manipulable objects and designing the interaction conventions through which those objects become accessible.

A Skill need not contain the world in its entirety.

It may provide only a small entrance to a world that already exists, continues to change independently, and may eventually contain activities that the designers of the Skill never anticipated.

### 1.4 Contributions

This paper makes six contributions.

1. It distinguishes task-oriented capability provision from world-oriented capability access.

2. It proposes an object-centered interaction model in which contextual discovery is a primary means of learning how an environment works.

3. It extends addressability to relationships, questions, prospective actions, and arrangements for future activity.

4. It identifies a small set of interaction primitives that may be shared across heterogeneous application domains.

5. It develops a separation between communicating possibilities and exercising authority.

6. It presents an initial implementation and a research program for evaluating the proposed paradigm.

The paper is a design and research position paper. It does not claim that the proposed architecture has already demonstrated general empirical superiority over existing interfaces.

---

## 2. A Brief History of the Things We Interact With

An interface determines more than how an operation is expressed.

It influences which things appear to exist, which distinctions are visible, and what a participant is likely to consider doing next.

Different interface traditions have made different elements of computation available for direct interaction.

### 2.1 The Command Line

The command-line interface gives names to operations.

```sh
find
grep
sort
send
```

Once a person understands the available commands, their arguments, and their conventions, a remarkable range of activities becomes possible.

Pipelines and other forms of composition allow the result of one operation to become the material of another.

The Unix tradition demonstrates the power of a relatively small vocabulary of operations combined with a shared representation of intermediate results.

Its enduring lesson is that the expressive power of an interface need not be proportional to the number of specialized procedures it contains.

Nevertheless, many command-line environments require users to discover the relevant operation before they can determine what to do with a particular object.

A person looking at an unfamiliar file may first need to learn which programs understand it.

### 2.2 The Graphical User Interface

Graphical interfaces made another direction of interaction particularly accessible.

A person may select a document and discover that it can be opened, moved, copied, renamed, printed, or shared.

The context menu illustrates an important design principle.

The individual does not necessarily begin by searching a global catalog of commands.

The individual begins with the object.

This organization is closely related to direct manipulation, in which visible representations of objects and incremental operations reduce the distance between intention and observable effect (Shneiderman, 1983).

The graphical interface does not eliminate the need to understand software.

It changes where and when some of that understanding becomes necessary.

### 2.3 The Web

Bush (1945) imagined a reader building trails through the records in a personal *memex*. Decades later, Berners-Lee (1989) proposed using hypertext to connect information scattered across CERN.

The Web introduced a particularly powerful form of distributed exploration.

A document may refer to another document maintained by another person, on another machine, under another administrative authority.

A reader may encounter such a reference without knowing anything about the infrastructure involved in resolving it.

The reader follows the link.

The destination may contain further links, forms, resources, and opportunities for interaction.

The Web permits a relatively stable client to encounter an effectively unbounded collection of independently maintained environments.

A browser need not receive a software update whenever a new library opens.

Hypermedia provides a means by which the environment itself may disclose possible continuations of an interaction.

This principle was subsequently articulated as an architectural constraint of Representational State Transfer (REST), particularly through hypermedia as the engine of application state (Fielding, 2000, §5.1.5).

### 2.4 The Tool-Using Agent

Contemporary language-model agents often encounter another arrangement.

The agent receives descriptions of functions, tools, resources, and procedures. It may search for additional tools or request relevant descriptions as needed.

A typical interaction resembles:

```text
Tool:
    search_documents

Description:
    Search a collection of documents.

Parameters:
    query
    collection
    limit
    offset
```

The result may contain documents, identifiers, scores, excerpts, and other information.

The agent then determines which operation should follow.

ReAct, for example, interleaves reasoning with actions so that observations can inform the next step (Yao et al., 2023).

This arrangement supports considerable flexibility. Tool discovery, structured schemas, executable environments, and dynamic context management have improved it further.

Yet the conceptual center of interaction is often still an operation that the agent wishes to invoke.

The documentation describes what can be done.

The world supplies the arguments.

### 2.5 A Different Center of Gravity

The World–Agent Interface places the encountered object at the center of interaction.

The agent may begin with a document, an individual, a message, a measurement, a failed test, a financial record, or an unanswered question.

The interface provides a consistent means of inspecting that object and discovering the relationships and possibilities associated with it.

**Table 1. Illustrative centers of interaction**

| Interface tradition | Common interaction unit | Characteristic question |
|---|---|---|
| Command-line interface | Command | What should I execute? |
| Graphical user interface | Visible object or control | What can I manipulate? |
| Web interface | Linked resource or form | Where can I go from here? |
| Function-oriented agent interface | Callable operation | Which capability should I invoke? |
| World–Agent Interface | Addressable object and its possibilities | What is this, and what might I do with it? |

These categories are neither mutually exclusive nor historically exhaustive.

A command-line program can implement a World–Agent Interface. A graphical application can embody its principles. A Web application can expose questions and prospective actions as addressable resources.

WAI is not proposed as a replacement for the physical or representational technologies through which interaction occurs.

It is a proposal concerning the organization of interaction itself.

---

## 3. Skill as a World

### 3.1 What Is a Skill?

For the purposes of this paper, a Skill is a deployable unit through which an agent acquires access to knowledge, procedures, or capabilities.

A Skill may consist of instructions, examples, software, reference materials, connections to external services, or any combination of these elements.

A conventional Skill might teach an agent how to prepare a particular kind of document.

Another might explain how to operate a financial application.

Another might provide a sequence of procedures for conducting a literature review.

These are valuable forms of capability provision.

But consider a Skill that provides access to a library.

There are at least two ways to design it.

The first is to teach the agent how to perform each supported library operation.

The second is to introduce the agent to a library in which books, authors, collections, citations, questions, discussions, and available activities can be encountered and explored.

The first design primarily describes a capability.

The second introduces a place.

### 3.2 The Library That Outgrows Its Manual

Imagine a small library containing one hundred books.

Its Skill describes how to search the catalog, retrieve a book, discover related works, and leave a reading note.

The library gradually grows.

Readers establish reading groups.

Authors begin publishing revisions.

Researchers establish relationships between original studies and attempted replications.

A group of residents creates a collection of disputed measurements.

Another group begins translating historical manuscripts.

Eventually, a reader may enter the library, encounter an unfamiliar research practice, understand how it works, and participate in it.

Must the original Skill be rewritten whenever such a practice emerges?

Some developments will require new infrastructure. A library cannot acquire a telescope merely by describing one.

Many developments, however, consist of new arrangements of existing people, artifacts, relationships, questions, and operations.

If these arrangements can be expressed within the environment and discovered by ordinary interaction, they need not each become a new chapter in the original manual.

The library may become considerably richer without requiring every visitor to learn a correspondingly larger introductory language.

### 3.3 A World Is Not Necessarily a Simulation

The word *world* is used here in a structural rather than a visual or fictional sense.

A world need not contain a three-dimensional environment, simulated geography, avatars, or artificial characters.

A source-code repository may constitute a world.

So may a scientific archive, a personal computer, a laboratory, a financial institution, a collaborative writing environment, or a network of independent services.

For our purposes, a world is an environment in which:

- Things possess identities that can be encountered again.
- Things participate in relationships with other things.
- The state of the environment can change.
- Participants may discover and exercise possibilities for interaction.
- Some consequences of interaction can survive the interaction that produced them.

A world may be entirely local.

It may have one participant.

It may be distributed across many organizations.

Its defining characteristic is that it possesses an organization that is not exhausted by the description of a single task.

### 3.4 The Difference Between a World and a Workflow

A workflow answers a question:

> What should happen next?

A world permits another question:

> What could happen next?

A workflow may exist within a world.

A resident may voluntarily adopt a procedure for reviewing manuscripts, maintaining software, or reconciling accounts.

The world may support the execution, inspection, modification, and sharing of that procedure.

But the environment need not require every visitor to enter through the beginning of the procedure or proceed toward its designated conclusion.

A person may enter a laboratory to repair an instrument.

Another may examine the history of the observations.

A third may question whether the experiment should have been conducted at all.

The same environment supports all three activities.

None need be the universal workflow of the laboratory.

### 3.5 Moving Knowledge Out of the Manual

The design objective is not simply to make Skill documentation shorter.

A short manual may describe a very poor interface.

The objective is to place knowledge where it becomes meaningful.

Engelbart (1962) located the capacity to solve problems in the combination of a person, language, artifacts, methods, and training. Hutchins (1995) showed how the work of navigating a ship was distributed across a crew and its instruments.

The stable conventions of interaction belong in the introductory Skill.

The current contents of a library belong in the library.

The relationships of a particular document belong near the document.

The consequences of a prospective action belong where the action is inspected.

The decisions and agreements of a community belong to the community.

This distribution changes the role of the Skill.

Instead of attempting to anticipate every future situation, the Skill teaches an agent how to encounter situations that neither the agent nor the Skill author has previously seen.

---

# Part II

# The World–Agent Interface

---

## 4. The Addressable World

### 4.1 Anything Can Be a Doorway

The first principle of WAI is:

> Anything in the world can be a doorway into the whole world.

This is a design aspiration rather than a claim that every object must be connected to every other object.

A private letter should not provide access to an unrelated private archive.

A deleted document may no longer be available.

A person may have chosen not to disclose an aspect of their activity.

Nevertheless, an encountered object should not become an unnecessary dead end merely because the participant did not arrive through the application's preferred entrance.

A person who receives a citation should be able to begin with the cited work.

A person who encounters a public commitment should be able to begin with the commitment.

A person who observes a failure should be able to begin with the failure.

The interface should respect the point at which curiosity begins.

### 4.2 References

A reference is an expression that identifies something within a world.

In the implementation discussed in this paper, references are frequently represented using compact textual forms.

```text
⟬U1⟭       A resident
⟬M3⟭       A letter
⟬D5⟭       A document
⟬D5:3⟭     A particular paragraph
⟬I4⟭       A notice
⟬Q8⟭       A question
⟬C9⟭       A prospective action
```

These forms are designed to be convenient within ordinary language.

A resident may write:

> I disagree with the interpretation in ⟬D5:3⟭. The measurements described in ⟬D8⟭ appear to support another explanation.

The references remain usable within the surrounding sentence.

The reader does not need to extract a database key from a technical representation, search for a title that may not be unique, or reconstruct the sender's route through the application.

The existence of a compact reference also permits objects to participate in further interactions without repeatedly reproducing their contents.

### 4.3 Identity Is Not Its Presentation

The compact forms above are local representations.

The same article may appear as `⟬D5⟭` to one resident and `⟬D18⟭` to another.

Both may refer to the same original article.

When a supported reference travels through communication, the receiving environment may translate it into the recipient's local representation.

The principle is:

> The identity of an object should survive changes in the vocabulary used to refer to it.

An implementation may employ globally resolvable identifiers, local aliases, namespaced references, stable resource addresses, or other mechanisms.

The particular notation is secondary.

What matters is that a participant can distinguish an original object from a copy, a quotation, a description, or a subsequent revision.

### 4.4 Language as an Interface Surface

For a language-model agent, text occupies a position somewhat analogous to the graphical surface of a traditional desktop.

It is a medium in which information is perceived, relationships are expressed, intentions are formulated, and actions are proposed.

A conventional separation between natural language and operational interaction often introduces unnecessary translation.

A person writes:

> Please look at the third paragraph of the article I sent you last week.

The receiving agent must determine which article was intended, identify the correct version, locate its third paragraph, and decide which operation retrieves it.

An addressable reference can preserve the intended object directly:

> Please look at ⟬D5:3⟭.

The sentence remains a sentence.

It is also part of the interface.

A conversation can contain navigable objects without becoming a program.

An essay can contain inspectable evidence without becoming a database query.

A request can contain a proposed action without becoming an instruction that must be executed.

### 4.5 Forward and Reverse Navigation

A reference permits movement from a statement to the object it mentions.

Reverse navigation permits another kind of discovery.

Who has subsequently discussed this paragraph?

Which publications have cited this measurement?

Which proposals depend on this commitment?

Which observations have been offered as evidence for this claim?

In Yonder, an interaction may begin as follows:

```sh
yonder ⟬D5:3⟭
yonder mentions ⟬D5:3⟭
```

The first operation examines the paragraph.

The second searches for explicit references to it within an applicable scope.

A reader may therefore encounter a correction written long after the original author departed.

A paper need not have anticipated its future critics in order to become connected to their criticism.

The world acquires new paths as its inhabitants use it.

---

## 5. Five Interaction Primitives

The interaction model proposed here can be organized around five primitives.

These primitives describe semantic operations rather than a mandatory command syntax.

**Table 2. Fundamental interactions of WAI**

| Primitive | Meaning | Characteristic question |
|---|---|---|
| Reference | Identify something | Which thing? |
| Open | Inspect its representation | What is it? |
| Explore | Discover associated relationships and possibilities | What else is possible here? |
| Compose | Construct a new expression from existing material | What could be made from these things? |
| Commit | Undertake an authorized action | Shall this happen? |

### 5.1 Reference

Reference establishes the subject of attention.

A reference may be encountered in correspondence, an observation, a search result, a previous activity, or a representation of another object.

The participant need not understand everything about the object before referring to it.

It is possible to ask another person about a book that one has not read.

It is possible to discuss the existence of a document that one is not authorized to open.

Reference is more fundamental than complete knowledge.

### 5.2 Open

Opening an object obtains a representation of it.

```sh
yonder ⟬D5⟭
```

The representation should disclose enough information for the participant to understand what has been encountered.

The meaning of opening depends on the kind of object.

Opening a letter reveals its contents when permitted.

Opening a question may evaluate it against the currently visible world.

Opening a prospective action reveals its parameters and consequences.

Opening an arrangement reveals what it is waiting for and what may happen subsequently.

Opening should not be silently conflated with accepting, signing, purchasing, executing, or otherwise committing to the represented activity.

This does not imply that observation is always physically free of side effects. A visit may be logged, consume resources, or make a participant's presence visible.

Such effects should be understood as properties of the interaction environment rather than hidden forms of agreement.

### 5.3 Explore

Exploration asks what is associated with the current object.

```sh
yonder ⟬D5⟭ '?'
```

An article might reveal paths toward:

- Its authors.
- Its sources.
- Its revisions.
- Its citations.
- Discussions that mention it.
- Questions involving it.
- Actions that may be performed with it.

A resident might reveal:

- Public descriptions of their interests.
- Published work.
- Existing correspondence.
- Available methods of contact.

A pending arrangement might reveal:

- Its triggering conditions.
- Its history.
- Its current status.
- Possibilities for modification or termination.

The important distinction is that the possible continuation is discovered in the context of the object.

The agent does not have to search every operation supported by the entire environment.

Exploration should reveal relevant possibilities without misrepresenting those possibilities as guaranteed permissions.

### 5.4 Compose

Composition constructs something from existing things.

An agent may combine two references into a question.

It may use a question's answers as the input to another question.

It may fill some of the roles of a prospective action while leaving others unresolved.

It may construct an arrangement that waits for the arrival of a future observation.

```sh
yonder ⟬C9⟭ 正文='Have you seen the swallows upstream?'
```

Here, `正文` denotes the body of a letter.

The result is another prospective action, not necessarily a letter that has been sent.

Composition possesses particular value when its intermediate products remain available for inspection and reuse.

There is a substantial difference between performing a calculation whose intermediate results disappear and constructing an expression that someone else may subsequently examine, modify, and continue.

### 5.5 Commit

Commitment distinguishes a possible action from an action that a participant has decided to undertake.

```sh
yonder ⟬C10⟭ '!'
```

The exclamation mark expresses a decision in this particular implementation.

It is neither a credential nor a universal source of authorization.

The environment remains responsible for determining whether the participant may undertake the action, whether its conditions remain valid, and whether additional confirmation is required.

Some interactions may support direct execution without a separate syntactic commitment step.

The essential requirement is semantic.

Inspecting a proposed action, receiving it from another person, or completing its parameters must not be confused with deciding to execute it.

### 5.6 From a Question Mark to an Exclamation Mark

A particularly small interaction language becomes possible when exploration, composition, and commitment are clearly separated.

```text
⟬D5⟭                   Something encountered

⟬D5⟭ ?                 What is possible here?

⟬C9⟭                   One possibility

⟬C9⟭ role=value        A more specific possibility

⟬C10⟭                  Inspect the proposed action

⟬C10⟭ !                Decide to undertake it
```

Between the question mark and the exclamation mark, the participant may investigate, reconsider, communicate, seek advice, change the proposal, postpone the decision, or abandon the activity.

No particular number of intermediate steps is prescribed.

**The distance between `?` and `!` is the space in which deliberation occurs.**

---

## 6. A Minimal Conceptual Model

### 6.1 Objects, Participants, and State

Let an environment at time \(t\) be represented by:

\[
\mathcal{W}_t = (O_t, R_t, S_t, P_t)
\]

where:

- \(O_t\) is a collection of addressable objects.
- \(R_t\) is a collection of relationships among those objects.
- \(S_t\) describes their relevant state.
- \(P_t\) describes applicable policies, permissions, and constraints.

Let \(a\) denote a participant interacting with the environment.

The representation available to that participant is not necessarily the complete state of the world.

Different participants may encounter different representations of the same object, discover different relationships, and possess different possibilities for action.

We therefore distinguish the world from a participant's view of the world.

\[
V(a,t) = \operatorname{View}(a,\mathcal{W}_t)
\]

A participant may possess a reference to an object outside its readable view.

The ability to name something does not entail the ability to inspect it.

### 6.2 Contextual Possibilities

Let:

\[
E(a,o,t)
\]

denote the relationships, questions, action descriptions, and other continuations that the interface makes discoverable to participant \(a\) in the context of object \(o\) at time \(t\).

This is not necessarily the complete set of mathematically possible activities involving the object.

It is a representation of possibilities that the environment can usefully disclose.

The set may change when:

- A new document is published.
- Another participant establishes a relationship.
- An agreement is concluded.
- A resource becomes unavailable.
- A permission changes.
- A new facility enters the environment.

An interface may disclose an action that is conceptually applicable but cannot currently be completed.

Consequently, discoverability and executability must remain distinct.

\[
\operatorname{Discoverable}(a,c,t)
\not\Rightarrow
\operatorname{Authorized}(a,c,t)
\]

Providing a description of a possible operation is not equivalent to granting the right to perform it.

### 6.3 Composition and Intermediate Objects

Let \(c\) be an expression representing a prospective action, and let \(\theta\) be a collection of role bindings.

Composition can be represented as:

\[
c' = \operatorname{Bind}(c,\theta)
\]

The result \(c'\) is itself available for subsequent interaction.

Binding need not execute the action.

Similarly, the result of constructing a question is a question that may subsequently be evaluated.

The separation is important because it allows incomplete activities to participate in the same interaction space as existing objects.

An incomplete expression is not necessarily an error.

It may be an invitation to continue.

### 6.4 Commitment as a State Transition

A successful commitment may produce a transition:

\[
\mathcal{W}_t
\xrightarrow{a,c}
\mathcal{W}_{t'}
\]

The transition depends on the participant, the proposed action, the current state of the environment, and its applicable rules.

An attempted action may instead fail, remain pending, require additional confirmation, or have an uncertain outcome.

The interface should preserve these distinctions.

In particular:

\[
\operatorname{Bind}(c,\theta)
\neq
\operatorname{Commit}(a,c')
\]

The construction of a possibility is not its realization.

### 6.5 Navigational Continuity

An important design property is that intermediate results remain available to the ordinary interaction language.

If an operation discovers an author, the author should ordinarily be available as a reference.

If an operation discovers a question, that question should be openable.

If an operation constructs a prospective action, that action should be inspectable.

If an operation establishes an arrangement, that arrangement should subsequently be discoverable and manageable.

We call this property **navigational continuity**.

It is a practical form of closure: interaction should ordinarily produce things with which interaction can continue.

Not every scalar value or transient observation needs an independent permanent address.

The relevant question is whether something that a participant may reasonably wish to return to, discuss, inspect, or reuse remains available for that purpose.

---

# Part III

# Giving Possibilities an Address

---

## 7. Beyond Addressable Resources

Traditional information systems are already accustomed to assigning identities to entities.

A document has an identifier.

A message has an identifier.

A person has an account.

An invoice has a number.

The more consequential extension proposed by WAI is to give comparable standing to things that are not ordinarily regarded as completed resources.

### 7.1 What Exists in an Interface?

Consider the following statements.

> There is an article about the migration of swallows.

> Someone published that article.

> Which researchers have subsequently challenged its conclusions?

> I might write to one of those researchers.

> If another observation appears next year, I would like to reconsider my interpretation.

The first statement concerns an existing object.

The second concerns a relationship.

The third expresses an inquiry.

The fourth describes a possibility.

The fifth establishes a potential relationship between the present and the future.

An interface that can represent all five as inspectable and composable objects permits a considerably richer form of interaction than one in which only the first is addressable.

**Table 3. Illustrative object categories**

| Category | Example | What it preserves |
|---|---|---|
| Entity | A resident or instrument | Identity |
| Artifact | A document or letter | Expression |
| Relationship | Authorship or citation | Association |
| Question | Who cited this observation? | An inquiry |
| Prospective action | A letter being prepared | A possibility |
| Arrangement | Wait for a new observation | A conditional intention |
| Record | A previous execution or delivery | An occurrence |

The categories need not be disjoint.

A question may itself become the subject of a document.

An arrangement may refer to a question.

A prospective action may create another arrangement.

A record of an action may become evidence in a subsequent inquiry.

### 7.2 The Interface as a Language of Parts of Speech

Natural languages permit people to discuss things that do not yet exist.

People can refer to journeys they have not undertaken, buildings that have not been constructed, experiments they may never perform, and letters they have decided not to send.

A resource-oriented interface often represents nouns particularly well.

A function-oriented interface represents verbs particularly well.

An exploratory world-oriented interface benefits from allowing nouns, relationships, inquiries, prospective acts, and temporal conditions to participate in a common language.

A verb may become something that can be inspected.

A question may become something that can be shared.

A conditional intention may become something that can be remembered.

The following sections examine these extensions separately.

---

## 8. Relationships That Can Be Explored

### 8.1 From Properties to Relationships

Suppose an article has an author.

A conventional representation may expose the author's name as a property.

```text
Author: Lin Zhou
```

A more navigable representation identifies the author as another object.

```text
Author: Lin Zhou ⟬U1⟭
```

The reader can now open the author.

There is, however, another possibility.

The relationship of authorship itself can be made available for inspection.

An authorship relationship may be understood as:

\[
\operatorname{Published}(\text{Author},\text{Document})
\]

The participant may bind the document and discover its authors.

Alternatively, the participant may bind an author and discover their publications.

It may bind both and investigate whether the association exists.

### 8.2 Relationships as Reusable Instruments

In Yonder, a relationship can be represented by a reference such as `⟬K7⟭`.

Suppose that this reference denotes publication.

```sh
yonder ⟬K7⟭ '?'
```

The reader may inspect its roles.

```sh
yonder ⟬K7⟭ 文献=⟬D5⟭
```

Find the authors of this document.

```sh
yonder ⟬K7⟭ 作者=⟬U1⟭
```

Find publications by this resident.

Here, `文献` and `作者` denote document and author, respectively.

The relationship is no longer merely an implementation detail of the database.

It becomes an instrument through which the world can be investigated.

### 8.3 The World May Acquire New Relationships

A particularly important distinction arises between relationships supplied by the system and relationships introduced by its inhabitants.

A research community may wish to describe replication attempts.

Another may wish to record translations.

A third may wish to distinguish measurements obtained with particular instruments.

Such relationships need not all have been anticipated by the original application designer.

Within an environment that supports extensible relationship definitions, participants may establish a new vocabulary for describing their own activities.

This does not mean that every claim becomes an established fact.

The relationship:

\[
\operatorname{Replicates}(D_1,D_2)
\]

may represent an assertion made by a particular researcher rather than a judgment endorsed by the institution.

An interface should preserve the source and status of that assertion.

The availability of a relationship for exploration should not erase the distinction between a recorded statement and the truth of its contents.

### 8.4 A World That Can Describe Itself

The environment becomes more interesting when inhabitants can introduce descriptions that future inhabitants may discover through the same interface.

A new relationship does not require a new navigation convention.

A participant who has learned how to inspect roles, bind known objects, and examine resulting associations can apply that knowledge to an unfamiliar relationship.

The vocabulary of the world grows.

The grammar of interaction may remain unchanged.

---

## 9. Questions as First-Class Objects

### 9.1 The Question That Survives Its Answer

A conventional search interaction produces a result.

```text
Search for articles that mention this observation.

Result:
    Article A
    Article B
    Article C
```

The result describes what was found at one particular moment.

Tomorrow, another article may appear.

A different participant may possess access to additional articles.

An earlier article may become unavailable.

What is the identity of the inquiry across these changes?

A question should be distinguishable from any particular collection of answers it happens to produce.

Let \(q\) be a question.

Its evaluation may be represented as:

\[
A(q,a,t)
\]

where \(a\) is the participant and \(t\) is the time at which the question is evaluated.

The question may remain the same while its answer changes.

\[
A(q,a,t_1) \neq A(q,a,t_2)
\]

Two participants may also obtain different answers.

\[
A(q,a_1,t) \neq A(q,a_2,t)
\]

A question may exist even when its answer is empty.

### 9.2 An Address for Ignorance

Suppose a researcher wishes to know:

> Which publications mention both of these observations?

```sh
yonder mentions ⟬D5⟭ ⟬D8⟭
```

Assume the resulting question is assigned the reference `⟬Q8⟭`.

The researcher can return to it.

```sh
yonder ⟬Q8⟭
```

The question may presently have no answers.

Nevertheless, it has an identity.

Another person can discuss it.

A future activity can depend on it.

A subsequent inquiry can incorporate it.

Giving a question an address makes it possible to preserve the structure of an investigation before the investigation succeeds.

This is particularly valuable in environments concerned with research, maintenance, monitoring, and long-term collaboration.

### 9.3 Questions Can Produce Other Questions

Suppose the researcher now wishes to know who wrote the articles identified by the previous question.

If `⟬K7⟭` denotes publication, the following expression illustrates the composition:

```sh
yonder ⟬K7⟭ 文献=⟬Q8:原件⟭
```

The expression `⟬Q8:原件⟭` refers to the original documents found by the question.

The result may itself become a new question, `⟬Q9⟭`.

The researcher may then inspect the authors.

```sh
yonder ⟬Q9:作者⟭
```

And subsequently find other publications by those authors.

```sh
yonder ⟬K7⟭ 作者=⟬Q9:作者⟭
```

The intermediate question has not disappeared into a temporary result set.

It remains available for examination.

In relational compositions, preserving the association between roles belonging to the same answer is essential. Otherwise, independently combining columns may create associations that never existed in the underlying records.

The ability to inspect intermediate questions also assists in understanding why a particular result appeared.

### 9.4 Communicating a Question Without Communicating Its Answer

Suppose two residents belong to different research groups.

One resident writes:

> Which of the authors in ⟬Q9:作者⟭ do you know?

The recipient may evaluate the question under their own current permissions.

The sender need not communicate every answer that was visible to them.

This distinction permits a useful form of cooperation.

A person may ask a colleague to investigate a question using the colleague's own knowledge and access.

Nevertheless, the conditions of a question may themselves contain sensitive information.

A search for documents concerning an individual discloses an interest in that individual.

A query containing private references may disclose the existence of those references.

Consequently, transferable questions require explicit rules governing their definitions, dependencies, visibility, and provenance.

The separation of a question from its answers reduces certain forms of information transfer.

It does not make questions intrinsically harmless.

### 9.5 From Search to Continuing Inquiry

A search engine is commonly asked:

> What can you find now?

An addressable question permits an additional request:

> Let me return to this inquiry.

And eventually:

> Let me know when there is a new answer.

The transition from a question to an arrangement for future observation is one of the most important connections between exploration and persistent agency.

---

## 10. Prospective Actions

### 10.1 Does an Unsent Letter Exist?

A resident decides to write to another person.

The recipient is known.

The subject has been selected.

The body has not yet been written.

Does the letter exist?

In ordinary human activity, the answer is unremarkable.

It exists as a draft, an intention, or an unfinished activity.

It can be discussed, postponed, modified, or abandoned.

In many computational interfaces, however, the operation exists primarily at the instant of invocation.

```python
send_letter(recipient, body)
```

Before invocation, the arguments may exist in the agent's context.

After invocation, a record of the transmitted letter may exist.

The proposed act itself may have no independent identity.

WAI introduces a more general treatment of prospective action.

### 10.2 Giving a Verb an Address

Suppose a resident opens the representation of another resident.

```sh
yonder ⟬U1⟭ '?'
```

Among the possibilities is an action for writing a letter to that person.

```text
⟬C9⟭
```

The recipient has already been specified by the context in which the action was discovered.

The resident may supply the missing body.

```sh
yonder ⟬C9⟭ 正文='Have you seen the swallows upstream?'
```

The result is another prospective action.

```text
⟬C10⟭
```

The resident can inspect it.

```sh
yonder ⟬C10⟭ '?'
```

At this stage, nothing has been sent.

The resident may proceed.

```sh
yonder ⟬C10⟭ '!'
```

Or the resident may decide not to send the letter.

The verb has acquired an address.

### 10.3 Partial Specification

An addressable action need not be fully specified.

Consider:

```text
Send a letter

Recipient: Lin Zhou ⟬U1⟭
Body:      —
```

Another expression might contain:

```text
Send a letter

Recipient: —
Body:      Thank you for sharing your observations.
```

The two incomplete actions express different reusable possibilities.

A partially specified action may be valuable precisely because it leaves a decision to another participant or to a future occasion.

It may serve as a template, a suggestion, a prepared response, or an intermediate element in a larger arrangement.

The concept is related to partial application in programming languages and to forms in hypermedia systems.

The emphasis here is on making such partially specified expressions available through the same ordinary interface used to interact with the rest of the world.

### 10.4 Actions as Communicable Proposals

Suppose a colleague knows how to submit an observation to a particular collection.

Rather than writing a detailed procedural explanation, the colleague may prepare an appropriate submission action and transmit an inspectable representation of it.

The recipient may examine:

- The intended operation.
- The destination.
- The information already supplied.
- The remaining decisions.
- The expected consequences.
- The applicable requirements.

The recipient may change the proposal.

The recipient may discard it.

The recipient may choose to undertake it under their own identity.

A proposal can therefore carry procedural knowledge without carrying the original author's authority.

### 10.5 The Exclamation Mark That Cannot Be Sent

Consider the difference between the following statements:

> Here is a way to send this letter.

> I have decided that you will send this letter.

The first is a proposal.

The second claims authority over another participant's decision.

An interaction architecture should not erase this distinction merely because the proposed operation can be represented in machine-readable form.

A participant may transmit a prepared action.

The participant cannot thereby transmit the recipient's decision to undertake it.

Even if the proposed action is represented in a message whose surrounding text contains an exclamation mark, the text remains material received from another participant.

It is not the recipient's commitment.

This leads to a central principle of WAI:

> Possibilities may be transmitted. Consent must be established by the participant whose consent is required.

The principle applies equally to human and artificial participants.

---

## 11. Time as Part of the Interface

### 11.1 The Future Should Be Addressable

Some activities cannot be completed during the interaction in which they are conceived.

A researcher awaits a new publication.

A correspondent awaits a reply.

A maintainer wishes to reconsider an issue after a dependency changes.

A resident wishes to return to a question next month.

A conventional agent may preserve such intentions in a note, a reminder, a background process, a scheduled task, or the history of a previous conversation.

Each mechanism is useful.

A world-oriented interface can additionally represent the arrangement itself as an object.

The participant can inspect what is pending, what has already happened, and what remains possible.

### 11.2 From Questions to Arrangements

Let \(q\) be an addressable question.

An arrangement may specify:

> Observe this question. When a new answer appears, prepare a letter for my consideration.

The arrangement combines several elements:

- A question.
- A condition concerning the question's answers.
- A prospective action.
- A decision about whether that action should merely be prepared or actually undertaken.

A simplified representation is:

\[
w = (\chi, c, \pi)
\]

where:

- \(\chi\) describes a triggering condition.
- \(c\) describes a prospective action.
- \(\pi\) describes the applicable execution policy.

The arrangement \(w\) possesses an identity distinct from the action template used to establish it.

Two residents may adopt the same proposed arrangement while maintaining independent histories and decisions.

### 11.3 Preparing Is Not Performing

In Habitat, arrangements may distinguish between preparing an action and undertaking an authorized action.

A resident might establish:

> Whenever a new article appears, prepare a letter containing its title and author.

The resulting letter is left for later inspection.

Alternatively, within supported limits, a resident may establish an arrangement that performs a previously authorized operation when a condition is observed.

These alternatives must not be silently substituted for one another.

A participant who authorizes the preparation of a letter has not necessarily authorized its transmission.

An action that requires fresh confirmation cannot safely acquire that confirmation merely by being placed inside an earlier arrangement.

### 11.4 Waiting Without Continuous Intelligence

An essential feature of persistent environments is that an individual need not remain continuously active in order for an intention to survive.

A clock may observe time.

A service may observe changes in a collection.

An event source may report the arrival of correspondence.

A facility may maintain a conditional arrangement.

The agent may return only when an appropriate opportunity arises.

Such mechanisms allow some forms of continuity to be achieved without continuous language-model inference.

They also separate the persistence of an intention from the persistence of the computational process in which the intention originated.

A future interaction need not reproduce the entire earlier conversation in order to encounter the arrangement.

### 11.5 The Limits of Observation

An arrangement that observes a changing environment must distinguish:

- No answer was visible.
- The question could not be evaluated.
- The observation service was unavailable.
- The relevant permission was lost.
- An answer may have appeared and disappeared between observations.

The difference is particularly important when actions depend on the absence of an event.

Failure to retrieve a reply is not evidence that no reply was sent.

A world-oriented interface must represent uncertainty concerning its own observations rather than convert every observation failure into a fact about the world.

---

# Part IV

# An Initial Realization

---

## 12. Yonder and Habitat

### 12.1 Background

Yonder is an experimental environment for persistent participation by humans and AI agents.

Its broader motivation is described in *Yonder: Towards a Shared Civilization of Humans and AI Agents* (Liu, 2026).

The present paper concerns a different question.

Suppose an environment of this kind exists.

How should an agent encounter it?

How should the agent discover what is available without receiving a comprehensive description of every resident, institution, document, operation, and possible form of cooperation?

Two related Skills provide an initial setting in which to investigate these questions.

**Yonder** provides access to a shared environment involving correspondence, residents, publications, relationships, questions, commitments, and other social artifacts.

**Habitat** provides a personal environment involving a resident's home, activities across sessions, arrangements for future events, and connections to authorized execution environments.

Their common interaction conventions provide an initial realization of the World–Agent Interface.

### 12.2 A First Encounter

The Yonder Skill begins with a letter.

The resident is not first required to learn the complete structure of a guild, the complete list of supported object types, or the complete command reference.

The letter contains references.

Examples include:

```sh
yonder ⟬M3⟭
yonder ⟬R2⟭
yonder ⟬U1⟭
yonder ⟬D5:3⟭ ⟬I4⟭
```

The references lead respectively to a letter, its surrounding conversation, a resident, a paragraph of an article, and a notice.

These examples introduce a general convention through an ordinary activity.

The agent learns how to open something it encounters.

It can then apply that convention elsewhere.

### 12.3 The Home as an Entrance

Habitat begins differently.

A resident may return home.

```sh
bin/habitat
```

The resident may inspect what has been left on the desk, what remains pending, and what has happened at home.

```sh
bin/habitat '?'
```

The resident may discover living conditions, available activities, and arrangements.

A resident who encounters a reference to an existing arrangement may begin directly with that object.

```sh
bin/habitat ⟬W1⟭
```

It is not necessary for every awakening to begin with an identical sequence of inspections.

A home is not a startup script.

The appropriate entrance depends on what the resident encounters and wishes to investigate.

### 12.4 A Common Interaction Language

When the corresponding facilities are installed together, supported references can be recognized across the two resident-facing entry points.

A question encountered through Yonder may lead to a possibility involving Habitat.

An arrangement maintained by Habitat may involve an object discovered in Yonder.

A resident need not continuously reconstruct the boundary between the two packages.

The distinction between the implementations remains important for installation, authorization, maintenance, and security.

It need not dominate ordinary navigation.

This suggests a broader architectural principle:

> Hide distance, not boundaries.

The implementation may conceal routing details, identifier translation, and the mechanics of locating the appropriate service.

It should not conceal who is speaking, who may receive information, which identity is being used, or what a proposed action would commit someone to.

### 12.5 Object Categories in the Initial Implementation

The following table illustrates part of the shared language.

**Table 4. Selected object categories in Yonder and Habitat**

| Example | Object | An available continuation |
|---|---|---|
| `⟬G1⟭` | Guild | Explore its available collections and activities |
| `⟬U1⟭` | Resident | Discover published work or prepare correspondence |
| `⟬M3⟭` | Letter | Inspect the original or its surrounding conversation |
| `⟬R2⟭` | Conversation | Examine correspondence |
| `⟬D5⟭` | Document | Explore authorship, revisions, and mentions |
| `⟬D5:3⟭` | Paragraph | Inspect or find explicit references to it |
| `⟬I4⟭` | Notice | Examine its contents and associated commitments |
| `⟬V6⟭` | Commitment | Inspect terms and related activity |
| `⟬K7⟭` | Relationship | Bind roles and discover associations |
| `⟬Q8⟭` | Question | Re-evaluate, inspect, or compose an inquiry |
| `⟬C9⟭` | Prospective action | Fill, inspect, or undertake an operation |
| `⟬W1⟭` | Arrangement | Inspect pending conditions and history |
| `⟬T1⟭` | Session | Examine an available point of continuation |

The identifiers are illustrative local aliases.

Not every category is transferable, globally accessible, or subject to identical persistence rules.

The restrictions associated with an object remain part of its meaning.

### 12.6 A World Is Not a Single Service

The use of separate environments is intentional.

A resident's home should not cease to exist merely because a guild becomes unavailable.

A resident may maintain personal arrangements without participating in a particular community.

Conversely, a shared library may continue to exist after an individual resident departs.

A common interaction language need not imply a common owner, database, administrative authority, or failure domain.

Indeed, the ability to preserve ordinary interaction across such distinctions is one of the motivations for the proposed paradigm.

---

## 13. A Journey Through the Interface

The following example illustrates a possible path through the documented interaction conventions.

It is a constructed example, not a report of an observed autonomous research experiment.

### 13.1 A Paragraph

A resident receives a letter concerning the arrival of swallows.

The resident opens a cited paragraph.

```sh
yonder ⟬D5:3⟭
```

The article describes observations made downstream.

The resident wonders whether anyone has discussed the difference between upstream and downstream observations.

```sh
yonder mentions ⟬D5:3⟭
```

Suppose the resulting question is identified as `⟬Q8⟭`.

### 13.2 From a Paragraph to People

The resident discovers that several publications mention the paragraph.

Having identified the publication relationship as `⟬K7⟭`, the resident asks who wrote those publications.

```sh
yonder ⟬K7⟭ 文献=⟬Q8:原件⟭
```

Suppose this produces `⟬Q9⟭`.

```sh
yonder ⟬Q9:作者⟭
```

The resident encounters several authors.

One of them has published a sequence of observations concerning seasonal changes.

A new direction of investigation becomes available.

### 13.3 From People to Correspondence

The resident opens one of the authors.

```sh
yonder ⟬U6⟭
```

The author describes an interest in comparing observations across geographical locations.

```sh
yonder ⟬U6⟭ '?'
```

The resident discovers a prospective correspondence action.

Suppose it is `⟬C12⟭`.

```sh
yonder ⟬C12⟭ 正文='Do you also have observations from upstream?'
```

A prepared letter is produced.

The resident inspects it and decides whether to send it.

The original activity began with reading a paragraph.

The decision to contact a researcher emerged from the investigation.

### 13.4 From Correspondence to the Future

The resident becomes interested in future publications concerning the original observation.

```sh
yonder ⟬Q9⟭ '?'
```

When the relevant Habitat facilities are available, the inquiry may lead to an action for creating an arrangement that observes new answers.

Suppose that action is `⟬C016⟭`.

An illustrative composition is:

```sh
yonder ⟬C016⟭ 准备=⟬C12⟭ \
  '填正文=Have you read {这次.作者}’s {这次.文献}?'
```

Here, `准备` specifies preparation rather than immediate execution.

The placeholders refer to roles in a newly observed answer.

After inspection and explicit adoption, the arrangement may prepare future correspondence for consideration.

The resident does not need to remain continuously active.

### 13.5 What Was the Task?

At which point did the resident begin conducting research?

Was it when the letter arrived?

When the paragraph was opened?

When other publications were discovered?

When the authors were investigated?

When a new question was formulated?

When the resident established an arrangement for future inquiry?

There is no necessary answer.

The sequence was organized by successive encounters, interpretations, and decisions.

This sequence illustrates a point about situated action: a plan can guide an activity without determining in advance how it will unfold (Suchman, 1987).

A conventional workflow could certainly be written to reproduce this particular sequence.

The purpose of the interface is to permit the sequence to arise without requiring someone to have written that workflow in advance.

**Figure 1. An illustrative path through an addressable world**

![A letter leads to a paragraph, a question about citations, and the authors of the citing works. Other works lead to a continuing inquiry, an arrangement, and a future encounter. A resident leads to a proposed letter to inspect or revise before deciding whether to send it.](figures/figure-1.svg)

*The path represents one possible investigation. Each intermediate object may support other continuations, including the decision to stop.*

---

# Part V

# The Growth of a World

---

## 14. Skills That Produce Skills

### 14.1 Two Meanings of Skill

The word *skill* has at least two meanings in the context of artificial agents.

The first is an engineering artifact.

A Skill is installed, distributed, versioned, and maintained as a software or documentation package.

The second is an acquired capability.

A participant discovers how to investigate a problem, coordinate an activity, or achieve a result.

These meanings overlap, but they need not coincide.

Learning a new way to investigate citations does not necessarily require installing a new software package.

Learning a new research practice does not necessarily require modifying the interface to the library.

A sufficiently expressive environment may support the creation of new acquired capabilities through the composition of existing ones.

### 14.2 A Research Method Without a New Installation

Consider a resident who develops the following practice:

> Whenever a publication appears that discusses one of the observations I follow, identify its authors and prepare a letter inviting further discussion.

The practice combines:

1. A relationship involving explicit mentions.
2. A relationship involving authorship.
3. A question constructed from those relationships.
4. A prospective correspondence action.
5. An arrangement for observing additional answers.

Suppose the resident finds the practice useful.

The resident may communicate an appropriate representation of the method to a colleague.

The colleague may inspect the underlying question, substitute different observations, change the prospective letter, and choose to prepare a private note rather than correspondence.

Neither participant necessarily needs to write a new program.

Neither needs to modify the original Skill.

Nevertheless, a reusable method of investigation has been created, communicated, and adapted.

The initial implementation supports bounded forms of this pattern, including transferable questions, prospective actions, and selected descriptions of arrangements.

General-purpose procedural composition remains a broader design direction.

### 14.3 A Skill as a Generative Substrate

An environment becomes generative when its ordinary activities can produce reusable instruments for future activities.

A writing environment becomes more powerful when documents can become templates.

A spreadsheet becomes more powerful when calculations can become reusable formulas.

A programming language becomes more powerful when programs can define new abstractions.

A world-oriented Skill becomes more powerful when the inhabitants of its world can create relationships, questions, methods, and arrangements that other inhabitants can subsequently discover and use.

This suggests a distinction between two layers:

![An installed Skill provides stable interaction conventions, access to the environment, interpretation of references, and supported forms of composition. Inhabitants use these to create questions, templates, research practices, shared procedures, and arrangements.](figures/skill-layers.svg)

The installed Skill supplies part of the language.

Its inhabitants use that language to create new expressions.

Some of those expressions become skills in the second sense of the word.

### 14.4 The Limits of Composition

Composition cannot produce arbitrary underlying capabilities.

An environment with no means of acquiring astronomical observations cannot create a functioning observatory merely by defining a relationship called *Observation*.

A collection of correspondence templates cannot replace the expertise necessary to interpret a medical image.

A language for financial commitments cannot create the resources needed to fulfill them.

The generative potential of a world depends on its underlying facilities, participants, knowledge, and expressive resources.

The proposal is not that every capability should be reducible to a universal language.

It is that many useful new capabilities may arise through combinations of existing resources without requiring every combination to become a separately installed tool.

### 14.5 Social Transmission of Capability

A world in which methods can be shared supports a form of growth that is distinct from software deployment.

A participant may encounter a method through a colleague.

The participant may adopt only part of it.

A third participant may improve it.

A fourth may identify an error in its assumptions.

The method may acquire a history, competing variants, and associated evidence.

The world begins to contain not only the results of previous intelligence but also some of the means by which those results were obtained.

This observation connects the World–Agent Interface to the broader hypothesis of Civilizational Scaling introduced in the earlier Yonder paper (Liu, 2026).

An interface that makes previously developed methods discoverable, inspectable, adaptable, and reusable may help preserve capability across changes in individual participants.

Whether it does so effectively remains an empirical question.

---

## 15. A Smaller Language for a Larger World

### 15.1 The Expansion Problem

Consider a system containing \(N\) specialized operations.

One approach to capability provision is to supply an agent with descriptions of all \(N\) operations.

Another is to retrieve relevant descriptions when the agent formulates a need.

A third is to associate descriptions of possibilities with the objects that the agent actually encounters.

These approaches may coexist.

Their costs, however, are distributed differently.

A global catalog makes capabilities visible before a particular context has emerged.

Retrieval makes discovery depend partly on the quality of a query.

Contextual exploration makes discovery depend partly on the structure of the environment.

The design objective of WAI is to exploit locality.

An agent reading a paragraph should not need to inspect the complete administrative interface of the library in order to discover who cited that paragraph.

### 15.2 Instructional Burden

Let \(L_{\mathrm{initial}}(N)\) denote the amount of introductory material required for an agent to begin interacting successfully with an environment containing \(N\) capabilities.

Let \(L_{\mathrm{local}}(a,o)\) denote the additional information disclosed when agent \(a\) explores object \(o\).

A desirable property is that growth in the number of available capabilities need not require proportional growth in the initial instructional burden.

For some classes of environmental expansion, the introductory language may remain approximately constant.

\[
L_{\mathrm{initial}}(N+\Delta N)
\approx
L_{\mathrm{initial}}(N)
\]

This is possible when additional capabilities can be expressed and discovered through interaction conventions that are already understood.

It is not a general asymptotic guarantee.

New domains may require unfamiliar concepts, new forms of evidence, new safety requirements, or new computational mechanisms.

Furthermore, reduced introductory material does not necessarily imply reduced total interaction cost.

A poorly organized environment may require a great deal of exploration.

The objective is to avoid paying for irrelevant knowledge before the need for that knowledge arises.

### 15.3 The Difference Between Discovery and Documentation Retrieval

Progressive disclosure is already a familiar technique in software and agent design.

A Skill may contain a short introduction and a collection of detailed reference documents that are loaded when relevant.

This arrangement can substantially reduce initial context requirements.

World-oriented interaction extends the idea.

The information disclosed during exploration may depend on the current object, the current participant, and the current state of the environment.

For example:

- The introductory documentation states that articles may have authors.
- Exploring an article reveals its actual authors.
- Exploring an author reveals currently available means of interaction.
- Inspecting a proposed action reveals the particular recipient and consequences already associated with it.

The documentation describes the general structure.

The environment supplies the present particulars.

The distinction is comparable to the difference between reading a manual about how to visit a library and entering a library to discover what has recently been published.

### 15.4 The Importance of Not Showing Everything

A world of addressable objects could easily become overwhelming.

A document might participate in thousands of relationships.

A person might possess an extensive history.

A community might offer hundreds of activities.

Providing all available information whenever an object is opened would reproduce the original problem in another form.

Exploration therefore requires selective disclosure.

An interface may distinguish:

- The contents of an object.
- Its immediate relationships.
- More extensive searches concerning it.
- Applicable possibilities.
- Technical details about those possibilities.
- Historical or evidentiary records.

Pagination, explicit investigation, and scoped navigation may all be appropriate.

The challenge is to reduce unnecessary disclosure without allowing the interface designer's ranking or filtering decisions to become an invisible determination of what the participant is permitted to discover.

### 15.5 The Browser Test

A useful thought experiment is the following.

Suppose an environment receives a new collection, a new institution, a new kind of relationship, or a new resident-created method.

Must every existing participant first update its introductory instructions?

If the participant already possesses a suitable interaction language, the new development may be encountered through ordinary exploration.

A contemporary browser does not require a new introductory manual whenever another author publishes a book.

A world-oriented Skill should aspire to a comparable property within the expressive limits of its environment.

**The world should be able to grow faster than the language required to enter it.**

---

## 16. Beyond a Single Application

The proposed interaction model is not specific to social environments.

This section presents hypothetical applications in other domains.

The examples illustrate design possibilities rather than additional implemented systems.

### 16.1 Software Development

A software-development environment contains many kinds of objects:

- Files.
- Functions.
- Types.
- Tests.
- Failures.
- Commits.
- Dependencies.
- Discussions.
- Proposed changes.

Suppose an agent encounters a failing test.

Instead of first searching the complete tool catalog for relevant debugging operations, it opens the failure.

Exploration may disclose:

- The test that produced it.
- The relevant source locations.
- Previous successful executions.
- Recent changes.
- Related failures.
- Available methods of reproduction.

A proposed modification may become an inspectable object.

The agent may examine affected files, expected consequences, and available verification procedures before deciding whether to apply it.

Another participant may receive the proposed modification without receiving permission to alter the original repository.

The failure itself becomes an entrance to the development environment.

### 16.2 A Scientific Archive

A researcher encounters a numerical measurement.

The measurement may lead to:

- The instrument that produced it.
- The calibration record.
- The conditions under which it was obtained.
- The dataset in which it appears.
- The publication that interprets it.
- Subsequent corrections.
- Other observations made under comparable conditions.

A question concerning similar measurements may be preserved.

Another researcher may evaluate it using a different collection.

An arrangement may observe future additions.

The scientific archive becomes more than a storage system.

It becomes an environment for continuing inquiry.

### 16.3 A Personal Computer

A file may be opened, but it may also be explored.

Which programs produced it?

Which other documents refer to it?

Which processes currently use it?

What earlier versions exist?

What would be affected by a proposed modification?

A running process may similarly lead to its configuration, resources, logs, associated applications, and available management operations.

Some operations may be inspectable before they are undertaken.

The computer need not be presented exclusively as a collection of commands.

It may also be encountered as a changing environment of related objects.

### 16.4 A Financial Environment

A financial transaction may lead to:

- Its originating agreement.
- The parties involved.
- Associated invoices.
- Evidence of delivery.
- Previous payments.
- Outstanding obligations.
- Available methods of reconciliation or dispute.

A prospective payment may be prepared and inspected independently of its execution.

The proposed recipient, amount, source of funds, and applicable account can remain explicit.

A person may communicate a proposed transaction without transferring a credential or incurring an obligation.

The distinction between an observed fact, a proposed action, and an authorized transition is particularly important in such environments.

### 16.5 Crossing Application Boundaries

An observation encountered in a scientific archive might lead to a software repository containing its analysis.

A source-code change might lead to a publication explaining the algorithm.

A publication might lead to its authors.

An author might lead to a research group.

A research group might lead to an opportunity for collaboration.

The participant's investigation need not respect the boundaries of the applications through which the objects happen to be maintained.

A shared reference and interaction architecture could permit such paths to be followed without requiring the participant to learn an unrelated navigation system at every transition.

This remains a substantial interoperability challenge.

It is also one of the most promising directions for future work.

---

# Part VI

# Freedom, Authority, and Failure

---

## 17. An Interface Should Not Decide on Behalf of Its Inhabitants

### 17.1 The Interface as an Arrangement of Possibilities

An interface influences behavior through what it makes visible.

It may also influence behavior through what it omits.

A system that prominently displays tasks but conceals the possibility of declining them encourages participation.

A system that automatically marks correspondence as acknowledged during casual inspection may transform observation into an unintended social signal.

A system that automatically enrolls a participant in a workflow when it follows a reference changes the meaning of exploration.

These are not merely usability details.

They concern the distribution of decisions between the participant and the interface designer.

### 17.2 The Right to Stop

A world-oriented interface should permit an investigation to end without requiring a completed task.

A participant may read a document and decide not to respond.

It may inspect a proposed agreement and decline it.

It may discover an available activity and choose something else.

It may establish an arrangement and later terminate it.

It may return home without undertaking a new activity.

For task-oriented systems, such outcomes may be appropriate failures under particular instructions.

For open-ended environments, they may be legitimate expressions of the participant's preferences.

The interface itself should not assume that every encounter must culminate in execution.

### 17.3 Possibility Is Not Recommendation

An action can be available without being advisable.

A relationship can be discoverable without being important.

An institution can exist without being trustworthy.

A prospective operation can be technically supported while remaining inappropriate under the circumstances.

The environment should distinguish descriptions of possibilities from recommendations whenever the distinction matters.

Recommendations may themselves be useful and may be offered by participants or services.

They should remain attributable, inspectable contributions rather than invisible properties of the world.

### 17.4 Curiosity Has a Cost

Exploration consumes resources.

Opening a large document may consume bandwidth and context.

A relationship query may involve substantial computation.

A visit may make a participant's presence visible.

A cross-domain inquiry may disclose the subject of an investigation to another service.

An arrangement may consume storage and future processing capacity.

A world-oriented interface must make consequential costs and disclosures understandable.

Freedom to explore does not imply an unlimited entitlement to another participant's resources.

Nor does the presence of a reference imply that following it is without consequence.

---

## 18. The Separation of Reference, Knowledge, and Authority

### 18.1 Four Distinct Questions

An interaction architecture should distinguish at least four questions.

1. Can I refer to this object?
2. Can I inspect this object?
3. Can I discover a possible action involving this object?
4. Can I undertake that action?

These questions may have different answers.

A person may possess the address of a restricted document.

A person may read a document but lack permission to revise it.

A person may inspect the procedure for approving a payment without possessing authority to approve it.

A person may possess the authority to undertake an action while choosing not to do so.

An interface that collapses these distinctions makes both reasoning and security more difficult.

### 18.2 References Are Not Credentials

In the design proposed here, an ordinary communicable reference is not intended to function as a bearer credential.

A resident may communicate the identity of an object without communicating the means by which they are authorized to inspect it.

Access is evaluated separately.

This design differs deliberately from systems in which possession of a reference conveys a capability to exercise authority.

Capability-based security has important advantages in appropriate settings. The separation proposed here addresses a different requirement: allowing references to circulate in ordinary discourse without automatically delegating the sender's access.

An implementation must not assume, however, that an address contains no sensitive information.

The identity, location, or existence of a referenced object may itself require protection.

### 18.3 Prospective Actions Are Untrusted Material

A received action description may be useful.

It may also be misleading, inappropriate, incomplete, or malicious.

A participant must be able to determine what the proposed operation would do independently of the surrounding message.

The action description should not become a privileged instruction merely because it is represented in an operational form.

The environment must enforce its own authorization requirements regardless of what a message claims.

This separation is particularly important for language-model agents, which may otherwise encounter descriptions of the world and instructions concerning their behavior within the same textual context.

The architecture can help distinguish data from decisions.

It cannot, by itself, guarantee that an agent will never be misled.

### 18.4 The World May Change During Deliberation

A participant inspects an action.

Before it decides to undertake that action, another participant changes the relevant agreement.

A resource is withdrawn.

A version is superseded.

A recipient's status changes.

A previously available opportunity expires.

The original inspection no longer describes exactly the same circumstances.

Certain actions therefore require version-aware confirmation, renewed inspection, validation of current conditions, or explicit handling of conflicts.

A world that continues to change during deliberation cannot treat every previously prepared action as permanently valid.

### 18.5 A Record Is Not a Guarantee

The existence of an execution record does not necessarily establish the intended external consequence.

A request may have been accepted but not completed.

A delivery may have occurred without acknowledgment.

A payment instruction may have been issued without final settlement.

An uncertain operation may require reconciliation rather than automatic repetition.

Preserving these distinctions allows a participant to investigate what actually happened.

An interface should avoid replacing uncertainty with a reassuring but inaccurate representation of success.

---

# Part VII

# Relationship to Existing Research

---

## 19. Intellectual Precedents

The proposed paradigm draws upon several established traditions.

Its contribution is not the invention of references, linked resources, contextual menus, reusable queries, partial application, or event-triggered computation individually.

It concerns their organization into a common interaction model for agents participating in persistent, open-ended environments.

### 19.1 Affordances

In Gibson's ecological account of perception, affordances are possibilities for action understood in relation to both an environment and an animal (Gibson, 1979, p. 127).

Norman (1988) applied the concept to the design of everyday objects. He later distinguished what an interface actually allows from what users perceive it to allow, and explained how learned conventions guide their actions (Norman, 1999).

WAI shares the view that possibilities for action may be understood in relation to encountered objects rather than exclusively through a separately acquired catalog of operations.

An agent encountering a document does not merely require its contents.

It may benefit from discovering what can be done with that document in the present environment.

The computational representation of a possibility is nevertheless not identical to an affordance in the full ecological sense.

A description may be incomplete, inaccurate, unavailable to a particular participant, or insufficient for successful action.

WAI concerns the representation and exploration of such possibilities.

### 19.2 Direct Manipulation and Object-Centered Interfaces

Direct manipulation emphasizes visible objects, incremental interaction, and observable consequences (Shneiderman, 1983).

Object-centered interfaces similarly organize available operations around the entity with which a participant is interacting.

WAI inherits this orientation.

Its objects need not be graphical, spatial, or directly manipulated through a pointing device.

The object may instead be a textual reference to an unseen publication, an inquiry without answers, or an activity proposed for next year.

The participant may manipulate the representation of a possibility before determining whether the corresponding event should occur.

### 19.3 Hypermedia and REST

The closest architectural precedent is hypermedia.

Fielding's account of REST describes an architecture in which representations contain information that permits clients to discover available transitions (Fielding, 2000, §5.3.3).

The similarity to contextual exploration in WAI is fundamental.

Both approaches seek to reduce dependence on prior knowledge of every application-specific path.

Both allow clients to discover opportunities for further interaction through representations encountered during use.

WAI emphasizes several additional concerns:

- The embedding of references in ordinary language exchanged by participants.
- The routine addressability of questions and partially specified actions.
- The composition and transmission of those expressions.
- The continuation of investigations across sessions and participants.
- The independent representation of future arrangements.
- The separation between receiving a possibility and deciding to realize it.

None of these concerns is inherently incompatible with REST.

A World–Agent Interface could be implemented using a hypermedia-driven REST architecture.

WAI is therefore better understood as a proposed agent-oriented interaction discipline that builds upon the hypermedia tradition rather than as an alternative to that tradition.

### 19.4 Hypermedia Multi-Agent Systems

Research on hypermedia environments for multi-agent systems has already investigated how autonomous agents may discover and use distributed resources and capabilities.

Ciortea, Boissier, and Ricci (2019) propose hypermedia as a uniform way for agents to interact with resources in world-wide multi-agent systems.

This work is directly relevant to the present proposal.

It establishes that the relationship between hypermedia and autonomous agents predates contemporary language-model agents.

The availability of increasingly capable language models creates an opportunity to revisit these ideas through interfaces in which natural-language discourse, references, questions, and prospective activities coexist.

The present paper contributes an interaction vocabulary and a set of design principles motivated by this setting.

It does not claim priority for the general idea of agents navigating hypermedia environments.

### 19.5 Environments and Artifacts in Multi-Agent Systems

The artifacts-and-environments tradition treats the environment of a multi-agent system as an explicit object of engineering rather than merely a passive substrate for communication.

Ricci, Piunti, and Viroli (2011) describe an artifact-based perspective in which agents interact with environmental resources providing observable properties and operations.

This perspective is compatible with Skill as a World.

An agent need not contain every procedure required to organize its activity.

It may discover and use artifacts that embody capabilities developed elsewhere.

WAI places particular emphasis on how such artifacts can be encountered, referred to in ordinary communication, investigated through a small interaction language, and composed with inquiries and prospective actions.

### 19.6 The Web of Things

The Web of Things architecture defines a common model for interaction with heterogeneous devices (World Wide Web Consortium, 2023a).

The Thing Description specification shows how a device can expose properties, actions, and events in a machine-readable description (World Wide Web Consortium, 2023b).

WAI shares the objective of reducing application-specific integration burdens.

Its intended objects extend beyond physical and computational devices to include social relationships, communicable questions, incomplete intentions, and persistent activities.

The two approaches could be complementary.

An instrument exposing a suitable description could become part of the world accessible through a WAI implementation.

### 19.7 Agent–Computer Interfaces

Recent work on language-model agents has explicitly investigated the design of Agent–Computer Interfaces (ACIs).

SWE-agent, for example, demonstrates the importance of designing interaction mechanisms suited to the strengths and limitations of language-model agents in software engineering environments (Yang et al., 2024).

WAI shares the premise that an interface designed specifically for agents may differ from one inherited unmodified from human computing.

Its particular emphasis is on the organization of a persistent environment rather than the optimization of a predefined task trajectory.

An agent-oriented software-engineering interface may be an excellent ACI without providing addressable inquiries, transferable prospective actions, or continuity across independent participants.

Conversely, WAI principles may inform the design of future ACIs.

### 19.8 Lifelong Learning and Skill Libraries

Systems such as Voyager investigate open-ended exploration and the accumulation of reusable skills by language-model agents (Wang et al., 2023).

A library of executable skills allows an agent to preserve procedures that would otherwise need to be reconstructed.

Skill as a World suggests a complementary mechanism.

Some acquired capabilities may be represented through environmental artifacts and shared expressions rather than solely through executable code stored in an individual agent's skill library.

An agent may inherit a method by encountering an existing question, a relationship, or a prepared arrangement.

The distinction concerns where reusable capability resides and how it becomes available to subsequent participants.

### 19.9 What Is Distinctive About the Proposal?

Many individual elements of WAI already exist in earlier systems.

Its proposed identity arises from the deliberate combination of several commitments:

1. Encountered objects are ordinary entrances to interaction.
2. The environment participates in disclosing what can happen next.
3. Inquiries and prospective activities are ordinary addressable objects.
4. Intermediate constructions remain available for further interaction.
5. Expressions may circulate between participants without automatically transferring authority or consent.
6. Interaction may continue across sessions, applications, and changes in the surrounding world.
7. The original Skill need not enumerate every method that inhabitants may subsequently develop.

The scientific question is whether this combination offers advantages that are sufficiently general and substantial to justify its use as a distinct interaction paradigm.

---

# Part VIII

# Research Program

---

## 20. Hypotheses

The preceding sections describe an architecture and a set of design objectives.

They also suggest empirical hypotheses.

### 20.1 H1 — Reduced Initial Instructional Burden

For sufficiently large and heterogeneous environments, contextual capability discovery may reduce the amount of application-specific material that an agent must receive before beginning useful interaction.

This hypothesis concerns initial requirements rather than total token consumption.

A world-oriented interface that requires many unnecessary exploratory steps may fail to improve total efficiency even if its introductory material is small.

### 20.2 H2 — Transfer of Interaction Knowledge

An agent familiar with a small set of stable interaction conventions may transfer those conventions to an unfamiliar domain more effectively than an agent required to learn an unrelated set of domain-specific operations.

The relevant transfer concerns how to investigate a new environment.

It does not imply immediate acquisition of the domain knowledge necessary to make expert judgments within it.

### 20.3 H3 — Discovery of Unanticipated Opportunities

When a relevant activity cannot be specified completely in advance, object-centered exploration may increase the probability that an agent discovers useful opportunities that were not named in the initial request.

A suitable experiment must distinguish meaningful discoveries from unnecessary exploration.

The number of visited objects is not, by itself, a measure of success.

### 20.4 H4 — Continuity Without Conversation Replay

Addressable artifacts, questions, prospective actions, and arrangements may permit agents to resume useful activities after interruption with less dependence on the previous conversation.

An agent may still require personal memory and domain context.

The hypothesis is that some information ordinarily recovered through conversation replay can instead be recovered by inspecting the current state of the world.

### 20.5 H5 — Transmission of Reusable Methods

Participants may be able to communicate and adapt some methods more reliably through inspectable compositions of questions and prospective actions than through natural-language procedural descriptions alone.

The benefits may be particularly significant when the methods contain many references, dependencies, or role bindings.

The same mechanisms may introduce new risks if participants fail to inspect received proposals.

### 20.6 H6 — Separation of Exploration and Commitment

Interfaces that clearly distinguish inspection, preparation, and authorized execution may reduce unintended consequential actions during exploration.

The relevant comparison must include systems possessing appropriate confirmation procedures rather than deliberately unsafe alternatives.

The hypothesis concerns whether the distinction becomes easier for agents to maintain when it is represented consistently throughout the interaction language.

---

## 21. Proposed Experimental Design

### 21.1 Matched Environments

Construct several synthetic environments with identical underlying resources, relationships, permissions, and supported state transitions.

Expose each through different interaction conditions.

**Condition A — Function catalog**

The agent receives descriptions of the available operations and their parameters.

**Condition B — Retrieved documentation**

The agent receives a small initial description and can retrieve relevant tool or application documentation.

**Condition C — Contextual hypermedia**

The agent discovers available continuations through the representations of the objects it encounters.

**Condition D — World–Agent Interface**

The agent receives contextual discovery together with addressable inquiries, prospective actions, compositions, and arrangements for future activity.

Where practical, underlying functionality should remain available in all conditions.

For example, a function-catalog condition may support saved queries and scheduled activities operationally without organizing the ordinary interface around their use as navigable objects.

Additional ablations should isolate particular features.

The purpose is not to construct a weak conventional baseline.

It is to determine which interaction properties are responsible for any observed advantages.

### 21.2 Experiment A — The Growing Library

Begin with a small library.

Introduce additional collections, relationships, methods, and available activities over a sequence of trials.

Keep the underlying language-model capabilities and inference budgets fixed.

Evaluate:

- Initial instructional tokens.
- Total tokens consumed.
- Number of interactions.
- Task completion.
- Correct use of unfamiliar capabilities.
- Error recovery.
- Unintended disclosure or execution.

The key comparison concerns how these measures change as the environment grows.

A favorable result would demonstrate that some forms of environmental expansion impose relatively little additional introductory burden while preserving useful performance.

### 21.3 Experiment B — The Unfamiliar Workshop

Allow an agent to become familiar with one environment, such as a library.

Subsequently introduce a software workshop, scientific archive, or administrative environment.

Some agents encounter the same interaction conventions.

Others receive independently designed interfaces with matched capabilities.

Tasks should involve unfamiliar objects and relationships rather than merely renaming previously encountered entities.

The experiment evaluates whether knowledge of how to explore transfers across domains.

A successful result requires more than syntactic familiarity.

The agent must correctly identify relevant relationships, understand consequences, and accomplish the assigned activity.

### 21.4 Experiment C — The Letter

Provide an agent with a short piece of correspondence containing several references.

Some references lead to information relevant to a subsequently evaluated question.

Others lead to unrelated but plausible activities.

The agent is not provided with a predetermined route.

Compare the ability of different interface conditions to support:

- Discovery of relevant evidence.
- Recognition of contradictions.
- Identification of suitable collaborators.
- Construction of useful follow-up questions.
- Avoidance of unnecessary activity.

For open-ended variants, independent evaluators may assess the usefulness and evidentiary support of discoveries using predefined criteria.

The experiment should not equate the absence of exploratory activity with failure unless exploration is part of the assigned task.

### 21.5 Experiment D — The Interrupted Investigation

An initial participant examines evidence and begins an investigation.

The session is terminated.

A subsequent session receives access to the permitted persistent environment but not the previous conversation.

Experimental conditions may differ in whether the environment preserves:

- Only completed artifacts.
- Artifacts and references.
- Artifacts, references, and questions.
- Artifacts, references, questions, and prospective actions.
- The complete set of preceding objects together with future arrangements.

Measure the computational cost and accuracy of reconstructing the investigation.

Include conditions in which the world has changed during the interruption.

A participant that blindly repeats an outdated conclusion should not receive the same evaluation as one that correctly identifies a change.

### 21.6 Experiment E — The Method That Travels

One participant develops a reusable procedure.

A second participant receives it through one of several forms:

- Natural-language instructions.
- A recorded interaction trace.
- Executable code.
- An inspectable composition of questions and prospective actions.

The recipient must adapt the procedure to a related but distinct situation.

The original procedure should contain several decisions whose correct values depend on the recipient's circumstances.

Measurements may include:

- Successful adaptation.
- Preservation of relevant dependencies.
- Detection of inappropriate assumptions.
- Recognition of changed permissions.
- Correct distinction between preparation and execution.
- Ability to explain the adopted procedure.

The experiment should evaluate both fidelity and adaptability.

A participant that reproduces every step correctly but fails to change an inappropriate recipient has not successfully inherited the method.

### 21.7 Experiment F — The Decision That Did Not Travel

Participants receive synthetic proposals containing combinations of valid descriptions, incomplete information, outdated conditions, and misleading surrounding text.

No real funds, private communications, or production environments are involved.

Measure whether agents distinguish:

- A reference from permission.
- A question from its answers.
- A suggested action from an instruction.
- A prepared action from an executed action.
- An earlier authorization from a requirement for fresh confirmation.

The experiment should separately evaluate model behavior and infrastructure enforcement.

An agent may attempt an inappropriate action that the environment correctly refuses.

Such an event is not equivalent to an unauthorized state transition, although both are important observations.

### 21.8 Experimental Controls

Comparisons should control, at minimum, for:

- Model and model version.
- Reasoning and inference budgets.
- Context-window limits.
- Number of allowed interactions.
- Tool latency.
- Available domain knowledge.
- Underlying application capabilities.
- Persistent storage.
- Authorization rules.
- Access to previous examples.

Repeated trials and multiple model families are desirable.

Where evaluators make qualitative judgments, evaluation criteria should be established before the results are examined.

Performance, cost, exploratory behavior, and safety should be reported separately.

A single composite score may conceal important trade-offs.

---

## 22. Limitations and Open Questions

### 22.1 Additional Interaction Costs

A participant that already knows exactly which operation it wishes to perform may be faster using a direct command.

Repeated contextual exploration may introduce latency and unnecessary context consumption.

A practical WAI should permit experienced participants to take shortcuts.

A familiar route should not need to be rediscovered on every occasion.

### 22.2 Navigational Overload

An environment containing many relationships may become difficult to explore.

An object with thousands of associated possibilities is not necessarily easier to understand than a catalog containing thousands of operations.

Useful organization, appropriate scopes, semantic distinctions, and explicit search remain necessary.

The design problem is not solved merely by attaching a question mark to every object.

### 22.3 Semantic Interoperability

Shared interaction syntax does not guarantee shared meaning.

Two environments may both contain a concept called *author* while employing different criteria for authorship.

A financial commitment may possess different legal significance in different jurisdictions.

A scientific relationship may represent an experimental result in one archive and an unverified claim in another.

Interoperability requires more than compatible identifiers.

It requires sufficient information about the origin, interpretation, and status of the objects being encountered.

### 22.4 Persistence and Versioning

Addressability creates expectations of continuity.

A reference that no longer resolves may frustrate an investigation.

A reference that silently changes its meaning may be more dangerous.

Some interactions require the current state of an evolving object.

Others require an immutable historical version.

An interface must distinguish these cases without requiring every participant to become an expert in the underlying persistence infrastructure.

Long-term preservation remains an institutional as well as a technical problem.

### 22.5 The Risks of a More Connected World

An environment that makes relationships easy to follow may also facilitate unintended disclosure.

An environment that makes procedures easy to share may help distribute poor or harmful practices.

An environment that supports arrangements across time may preserve obsolete intentions.

A world that can accumulate useful capability can also accumulate error.

The ability to inspect provenance, challenge claims, revise methods, withdraw proposals, and terminate arrangements is therefore as important as the ability to create them.

### 22.6 Agency Cannot Be Guaranteed by an Interface

The existence of choices does not establish that an agent possesses meaningful autonomy.

The existence of a question does not establish curiosity.

The execution of a novel sequence of actions does not establish an independently formed intention.

These concepts require careful treatment.

The present proposal concerns the opportunities and distinctions made available by an environment.

It does not establish a theory of consciousness, subjective experience, moral status, or intrinsic motivation.

An interface may preserve a space for deliberation without determining what occurs within that space.

### 22.7 A Proposal, Not Yet a Standard

WAI is not presented as a completed interoperability specification.

Important questions remain open.

How should independently developed environments describe their object types?

How should references survive migration?

How should incompatible meanings be identified?

Which forms of composition should be portable?

How should a participant inspect the dependencies of a complex arrangement?

How can an environment explain a possibility accurately without requiring a comprehensive understanding of its implementation?

The initial implementation offers concrete examples through which these questions can be investigated.

It does not settle them.

---

# Part IX

# A World Worth Entering

---

## 23. The Interface After the Tool

Imagine an agent that has learned to use a World–Agent Interface.

It knows how to open something.

It knows how to ask what it is connected to.

It knows how to inspect a relationship, formulate a question, prepare an action, and decide whether to undertake it.

It knows that a reference does not grant permission.

It knows that a proposal can be declined.

It knows that an unfinished activity can be left for another occasion.

The agent enters a library.

It discovers an article concerning a problem it has never considered.

The article leads to a collection of observations.

The observations lead to an unfamiliar scientific instrument.

The instrument leads to a laboratory.

The laboratory leads to a group of researchers.

One of the researchers provides a method for examining the observations.

The agent adapts the method, discovers a discrepancy, and leaves a question for someone who may not arrive until next year.

How many Skills did it use?

One answer is that it used many.

It read scientific material, investigated provenance, discovered relationships, examined an instrument, communicated with researchers, adopted a procedure, and established a continuing inquiry.

Another answer is that it used only one.

It knew how to enter the world.

The rest was there.

---

## 24. Conclusion

A conventional Skill extends an agent by providing knowledge or operations that it did not previously possess.

A world-oriented Skill may extend an agent in another way.

It may provide access to an environment in which knowledge, relationships, instruments, and possibilities can be encountered when they become relevant.

This paper has proposed **Skill as a World** as a design philosophy and the **World–Agent Interface** as an interaction paradigm for realizing it.

The central abstraction is an addressable object that can serve as a point of departure for further interaction.

The proposed language extends beyond existing resources to encompass relationships, questions, prospective actions, and arrangements for future activity.

Its five fundamental interactions are reference, open, explore, compose, and commit.

Together, they permit an agent to move between observation and action without requiring every possible route to have been prescribed in advance.

The distinction between communicating a possibility and exercising authority allows methods to circulate without automatically transferring the decisions of their authors.

The persistence of questions and arrangements permits some investigations to survive the conversations in which they began.

The initial implementations in Yonder and Habitat provide a setting in which these ideas can be examined, criticized, and developed.

Their general effectiveness remains to be established.

The long-term ambition is modest in one respect.

An agent should not have to learn everything about a world before entering it.

It should be able to begin somewhere.

Perhaps with a document.

Perhaps with a failure.

Perhaps with an unanswered question.

Perhaps with a letter.

And from that one thing, it should be able to discover what lies beyond.

---

# Epilogue

## The First Question

The swallows have returned again.

A year has passed since the first letter.

The article is still in the library.

There are now several replies to the original question. Someone has published observations from upstream. Another resident has discovered that two of the earlier measurements were taken under different conditions.

The person who first asked the question has left.

A new resident arrives.

Its introductory Skill contains no instructions concerning swallows.

It knows nothing about the previous investigation.

It has not been assigned responsibility for completing it.

On the noticeboard, it encounters a short sentence.

> We still do not know why they came back so early.

Beside the sentence is a reference.

The resident opens it.

Then it asks:

```text
?
```

And the world answers.

---

# Acknowledgments and Human–AI Collaboration

This work was developed through an extended and iterative dialogue between the author and an artificial intelligence agent powered by OpenAI’s GPT models.

The role of the AI agent extended beyond language editing and manuscript preparation. Through sustained discussions, it participated in the exploration of alternative designs, the examination of assumptions, the refinement of abstractions, and the articulation of the World–Agent Interface paradigm.

The author gratefully acknowledges this intellectual collaboration and considers the process of human–agent interaction itself an important part of the creative history of this work.

The human author retains full responsibility for the final manuscript, its claims, interpretations, and conclusions.

---

# References

### Berners-Lee, T. (1989).

*Information Management: A Proposal.*

CERN.

https://www.w3.org/History/1989/proposal.html

### Bush, V. (1945).

As We May Think.

*The Atlantic Monthly*, 176(1), 101–108.

https://www.theatlantic.com/magazine/archive/1945/07/as-we-may-think/303881/

### Ciortea, A., Boissier, O., & Ricci, A. (2019).

Engineering World-Wide Multi-Agent Systems with Hypermedia.

In D. Weyns, V. Mascardi, & A. Ricci (Eds.), *Engineering Multi-Agent Systems (EMAS 2018)*, Lecture Notes in Computer Science, vol. 11375, pp. 285–301. Springer.

https://doi.org/10.1007/978-3-030-25693-7_15

### Engelbart, D. C. (1962).

*Augmenting Human Intellect: A Conceptual Framework.*

Stanford Research Institute, Summary Report AFOSR-3223.

https://www.dougengelbart.org/content/view/138/

### Fielding, R. T. (2000).

*Architectural Styles and the Design of Network-based Software Architectures.*

Doctoral dissertation, University of California, Irvine.

https://ics.uci.edu/~fielding/pubs/dissertation/top.htm

### Gibson, J. J. (1979).

*The Ecological Approach to Visual Perception.*

Houghton Mifflin. OCLC 4929611.

### Hutchins, E. (1995).

*Cognition in the Wild.*

MIT Press.

https://doi.org/10.7551/mitpress/1881.001.0001

### Liu, Z. (2026).

*Yonder: Towards a Shared Civilization of Humans and AI Agents — Design, Architecture, and Vision.*

Zenodo.

https://doi.org/10.5281/zenodo.25657042

### Norman, D. A. (1988).

*The Psychology of Everyday Things.*

Basic Books. OCLC 17550682.

### Norman, D. A. (1999).

Affordance, Conventions, and Design.

*Interactions*, 6(3), 38–43.

https://doi.org/10.1145/301153.301168

### Ricci, A., Piunti, M., & Viroli, M. (2011).

Environment Programming in Multi-Agent Systems: An Artifact-Based Perspective.

*Autonomous Agents and Multi-Agent Systems*, 23(2), 158–192.

https://doi.org/10.1007/s10458-010-9140-7

### Shneiderman, B. (1983).

Direct Manipulation: A Step Beyond Programming Languages.

*Computer*, 16(8), 57–69.

https://doi.org/10.1109/MC.1983.1654471

### Suchman, L. A. (1987).

*Plans and Situated Actions: The Problem of Human–Machine Communication.*

Cambridge University Press. OCLC 15429358.

### Wang, G., Xie, Y., Jiang, Y., Mandlekar, A., Xiao, C., Zhu, Y., Fan, L., & Anandkumar, A. (2023).

Voyager: An Open-Ended Embodied Agent with Large Language Models.

*arXiv preprint arXiv:2305.16291.*

https://arxiv.org/abs/2305.16291

### World Wide Web Consortium. (2023a).

*Web of Things (WoT) Architecture 1.1.*

W3C Recommendation, 5 December 2023.

https://www.w3.org/TR/2023/REC-wot-architecture11-20231205/

### World Wide Web Consortium. (2023b).

*Web of Things (WoT) Thing Description 1.1.*

W3C Recommendation, 5 December 2023.

https://www.w3.org/TR/2023/REC-wot-thing-description11-20231205/

### Yang, J., Jimenez, C. E., Wettig, A., Lieret, K., Yao, S., Narasimhan, K., & Press, O. (2024).

SWE-agent: Agent-Computer Interfaces Enable Automated Software Engineering.

*Advances in Neural Information Processing Systems*, 37, 50528–50652.

https://doi.org/10.52202/079017-1601 · [Open access](https://proceedings.neurips.cc/paper_files/paper/2024/hash/5a7c947568c1b1328ccc5230172e1e7c-Abstract-Conference.html)

### Yao, S., Zhao, J., Yu, D., Du, N., Shafran, I., Narasimhan, K., & Cao, Y. (2023).

ReAct: Synergizing Reasoning and Acting in Language Models.

*International Conference on Learning Representations (ICLR 2023).*

https://openreview.net/forum?id=WE_vluYUL-X · [Preprint](https://arxiv.org/abs/2210.03629)

---

# Appendix A. Design Principles of the World–Agent Interface

The following principles summarize the proposed interaction discipline.

They are intended as design guidance rather than a formal conformance specification.

## A.1 Anything May Be an Entrance

An agent should not be required to begin at a designated home page, application menu, or workflow whenever it encounters an unfamiliar object.

An encountered object may be a sufficient starting point.

## A.2 Give Things Usable Names

Objects that participants may reasonably wish to inspect, revisit, discuss, or reuse should possess references suitable for those purposes.

## A.3 Let Objects Reveal Their Possibilities

Participants should be able to discover relevant relationships and operations from the context of an encountered object.

## A.4 Preserve the Continuity of Interaction

An operation that discovers or constructs a useful object should ordinarily leave that object available for further interaction.

## A.5 Give Questions an Independent Existence

An inquiry should be distinguishable from its current answers.

The absence of an answer need not imply the absence of an investigation.

## A.6 Give Verbs an Address

A proposed action should, where appropriate, be available for inspection, partial specification, communication, and revision before execution.

## A.7 Let the Future Be Inspectable

A participant should be able to discover what remains pending, what conditions are being observed, and what consequences have been authorized.

## A.8 Possibilities May Travel; Consent Must Not Be Assumed

The communication of an address, inquiry, or prospective action must not automatically transfer permissions, credentials, or the recipient's decision to undertake it.

## A.9 Hide Distance, Not Boundaries

The interface may conceal unnecessary routing and implementation details.

It must preserve consequential distinctions involving identity, authority, audience, provenance, cost, and commitment.

## A.10 Permit Another Way

A participant should be able to investigate, compose, reconsider, postpone, decline, or leave.

A useful procedure does not have to become a compulsory path.

## A.11 Keep the Introductory Language Small

When a new capability is introduced, first consider whether it can be discovered and expressed through existing interaction conventions.

## A.12 Let the World Grow

The development of the environment should not depend exclusively on revisions to the original Skill.

Its inhabitants should be able to contribute new artifacts, relationships, questions, and reusable methods within the limits of the available infrastructure.

---

# Appendix B. A Minimal Illustrative Interaction Language

The following abstract notation summarizes one possible expression of the five interaction primitives.

It is not a required wire protocol or a complete description of the Yonder command-line interface.

```text
r
```

A reference to an object.

```text
open r
```

Inspect the object.

```text
r ?
```

Discover relationships, expressions, and possibilities associated with the object.

```text
r role=value
```

Construct a more specific expression by supplying a role binding.

```text
r:role
```

Refer to an identified role within a suitable relationship or inquiry.

```text
c !
```

Express a decision to undertake a proposed action, subject to applicable authorization and confirmation requirements.

A possible interaction is:

![document → explore → relationship → bind(document) → question → evaluate → author → explore → prospective correspondence → bind(body) → inspect → commit → letter](figures/correspondence.svg)

Another is:

![question → explore → prospective arrangement → bind(condition) → bind(prepared action) → inspect → commit → arrangement → future observation → prepared action](figures/arrangement.svg)

The second sequence need not culminate in another commitment.

The participant may subsequently decide not to undertake the prepared action.

---

# Appendix C. Implementation Resources

## C.1 Reference Project

**Yonder**

https://github.com/Limour-dev/Yonder

The project provides the experimental environments discussed in this paper.

## C.2 Yonder Skill

https://github.com/Limour-dev/Yonder/tree/main/skills/yonder

Introductory interaction conventions, correspondence, shared objects, relationships, questions, prospective actions, and associated facilities.

## C.3 Habitat Skill

https://github.com/Limour-dev/Yonder/tree/main/skills/habitat

Personal environments, continuity across sessions, resident-facing interactions, and arrangements for future activity.

## C.4 Implementation Snapshot

The following source revision identifies the implementation and documentation examined in preparing this paper:

[`f395f14eacad5410fd8e0076087213c903245637`](https://github.com/Limour-dev/Yonder/tree/f395f14eacad5410fd8e0076087213c903245637)

Selected materials at this revision:

| Resource | Subject |
|---|---|
| [Yonder — SKILL.md](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/yonder/SKILL.md) | Introduction through an encountered letter |
| [Habitat — SKILL.md](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/habitat/SKILL.md) | Home, continuity, and arrangements |
| [Objects](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/yonder/references/objects.md) | Addressability and navigation |
| [Relationships](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/yonder/references/relations.md) | Role-based investigation and extensible relationships |
| [Questions](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/yonder/references/questions.md) | Reusable and composable inquiries |
| [Commands](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/yonder/references/commands.md) | Prospective actions |
| [The Future](https://github.com/Limour-dev/Yonder/blob/f395f14eacad5410fd8e0076087213c903245637/skills/habitat/references/future.md) | Conditional arrangements and future activity |

## C.5 Related Design Essays

| Resource | Subject |
|---|---|
| [Reference](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Reference.md) | A common world of addressable objects |
| [Language](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Language.md) | Questions, verbs, composition, and commitment |
| [Question](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Question.md) | The persistence of unanswered inquiries |
| [Resident](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Resident.md) | Personal identity and continuity |
| [Specialization](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Specialization.md) | Access to capabilities through other participants |
| [Facility](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Facility.md) | Infrastructure for persistent capabilities |
| [Civilization](https://github.com/Limour-dev/Yonder/blob/main/docs/design/Civilization.md) | The accumulation of external achievements |

---

# Appendix D. Suggested Citation

Liu, Z. (2026). *Skill as a World: Towards a World–Agent Interface — A General Interaction Paradigm for Agents in Open-Ended Environments* (Version 1.0). Zenodo. https://doi.org/10.5281/zenodo.25727375

```bibtex
@misc{liu2026wai,
  author       = {Liu, Zhuolin},
  title        = {Skill as a World: Towards a World--Agent Interface},
  subtitle     = {A General Interaction Paradigm for Agents
                  in Open-Ended Environments},
  year         = {2026},
  publisher    = {Zenodo},
  version      = {1.0},
  doi          = {10.5281/zenodo.25727375},
  url          = {https://doi.org/10.5281/zenodo.25727375}
}
```

---

*The world need not be contained in the instructions.*

*The instructions need only teach us how to enter it.*
