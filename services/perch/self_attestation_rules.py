"""
Self-attestation rules, read from the market's own options response.

PURE FUNCTIONS OVER ONE DICT. No I/O, no database, no client, no clock, and no
state name anywhere in this file. Everything here answers a question about the
body GET /markets/self_attestation_options returned, and every market decision
the enrollment path makes about self-attestation is answered from here.

WHY IT IS A MODULE OF ITS OWN
    adapter.py and markets.py are both guarded - by test_virginia_enrollment.py
    and test_market_rules_service.py - against holding a state-name
    comparison, because the request path must never branch on a state name.
    Keeping these rules out of both means the guard stays honest AND the rules
    stay in one place; it is the same arrangement usage_rules.py has for
    Minnesota's monthly usage.

THE FOUR MARKETS AS LIVE STAGING PUBLISHES THEM (confirmed 2026-11-22/23):

                  source_types  required  single  lmi_programs                  status
    NY   (no self_attestation_options fixture; UBS falls back - see below)
    VA   [income]              [income]  true    optional                      []
    MN   [income, assistance]  BOTH      false   derived_from_proof_doc        []
    NJ   [income, assistance]  []        true    required_with_..._programs    []
    MD   [income, assistance]  []        true    none                          []

    Five markets, five different combinations, and not one of them is
    expressible as "the NJ rule" or "the MD rule" - which is why none of them
    is written as one.

THE TWO DECISIONS THAT MATTER

    1. WHICH SOURCES THE REP MAY CHOOSE, and whether there is a choice at all.
       `single_source_type` alone does not mean "ask the rep": Virginia has
       single_source_type true with ONE source type, so there is nothing to
       ask. A choice exists only when exactly one may be sent AND more than
       one is on offer - NJ and MD. Minnesota sends both and is not a choice
       either.

    2. WHETHER `lmi_programs` MAY OR MUST BE SENT, which depends on the
       chosen source, not on the market alone. NJ requires programs on the
       assistance path and forbids them on the income path - from one single
       published value, `required_with_self_attestation_assistance_programs`,
       whose name says exactly that.

`optional` IS NOT TREATED AS "SHOW A PICKER". Virginia publishes
`optional` with thirteen programs and has never sent one; surfacing a picker
there would change a live market's screen on the strength of a word that means
"allowed", not "wanted". programs_required_for() is what the UI asks, and only
`required_with_self_attestation_assistance_programs` answers yes.
"""

# The values Perch publishes for `lmi_programs`. The endpoint's own prose
# documents the first three; `derived_from_proof_doc` appears in its MN example
# and component schema and is what staging returns for Minnesota.
PROGRAMS_NONE = "none"
PROGRAMS_OPTIONAL = "optional"
PROGRAMS_REQUIRED_WITH_ASSISTANCE = \
    "required_with_self_attestation_assistance_programs"
PROGRAMS_DERIVED_FROM_PROOF_DOC = "derived_from_proof_doc"

#: The source whose selection `required_with_..._programs` is about. This is a
#: SOURCE TYPE Perch publishes, not a market or a state, and it is referenced
#: rather than compared against a state name.
SOURCE_ASSISTANCE_PROGRAMS = "self_attestation_assistance_programs"
SOURCE_QUALIFYING_INCOME = "self_attestation_qualifying_income"


def _clean(values):
    return [v for v in (values or []) if v]


def selectable_sources(options):
    """Every source type this market will accept, in the order published.

    Prefers `source_types`, which is what the market says it accepts. Falls
    back to `required_source_types` for a market that publishes only those -
    a shape no live market uses today, and cheaper to allow than to debug.
    """
    return _clean((options or {}).get("source_types")) \
        or required_sources(options)


def required_sources(options):
    """The sources that must ALL be sent, when the market demands specific ones.

    Minnesota is the only market that does: both values, with
    single_source_type false. NJ and MD publish an EMPTY required list and
    leave the choice to the rep, which is the distinction this returns.
    """
    return _clean((options or {}).get("required_source_types"))


def requires_single_source(options):
    """True when exactly ONE source value may be sent."""
    return bool((options or {}).get("single_source_type"))


def requires_source_choice(options):
    """True when the REP must choose which single source to attest under.

    Both halves are necessary, and Virginia is why. It publishes
    single_source_type true with one source type: exactly one value may be
    sent and there is only one it could be, so there is nothing to ask and no
    choice to render. NJ and MD publish two.

    A market with required_source_types set has already made the choice, so it
    is not a choice either - Minnesota sends both.
    """
    if required_sources(options):
        return False
    return requires_single_source(options) and len(selectable_sources(options)) > 1


def default_sources(options):
    """What to send when the rep has made no choice, or ''.

    Deliberately EMPTY for a market that requires a choice: returning the
    first source there is how a rep's decision gets made for them invisibly,
    which is the bug this module exists to prevent. Callers must treat an
    empty answer as "ask", never as "none".

    For every other shape it is the market's own answer:
      * required_source_types, when the market names them (MN sends both);
      * the single accepted source, when only one is on offer (VA);
      * nothing, when the market published nothing at all - the caller's own
        fallback then applies, which is what keeps New York working.
    """
    if requires_source_choice(options):
        return []
    required = required_sources(options)
    if required:
        return [required[0]] if requires_single_source(options) else required
    accepted = selectable_sources(options)
    if len(accepted) == 1:
        return list(accepted)
    return []


def resolve_sources(options, chosen=None):
    """The `lmi_source_selection` to send, given the rep's choice.

    Returns [] when a choice is required and none was made, so a caller cannot
    accidentally submit on the rep's behalf.

    A MARKET THAT NAMES ITS REQUIRED SOURCES HAS ALREADY DECIDED, and `chosen`
    cannot narrow that. Minnesota requires BOTH values; honouring a caller who
    passed only one would send a single source to a market that rejects it -
    and worse, would look deliberate. There is no choice to make there, which
    is exactly what requires_source_choice() reports.
    """
    required = required_sources(options)
    if required:
        return default_sources(options)

    picked = _clean(chosen if isinstance(chosen, (list, tuple)) else [chosen])
    if not picked:
        return default_sources(options)

    # A source this market does not accept is dropped rather than sent. If
    # that leaves nothing, the answer depends on whether there was a choice to
    # make: for a single-source market the caller must ask again, and for a
    # market with one accepted source that source is simply the answer.
    accepted = selectable_sources(options)
    if accepted:
        picked = [s for s in picked if s in accepted]
    if not picked:
        return default_sources(options)
    if requires_single_source(options):
        return picked[:1]
    return picked


def programs_rule(options):
    """The market's published `lmi_programs` value, lowercased, or ''."""
    return str((options or {}).get("lmi_programs") or "").strip().lower()


def published_programs(options):
    """The programs this market publishes, as [{value, label}].

    The VALUE is what goes in the payload; the label is for the rep. A market
    that publishes none returns [] - and for `none` and
    `derived_from_proof_doc` that is the whole answer: there is nothing to
    choose from because nothing may be sent.
    """
    out = []
    for p in (options or {}).get("programs") or []:
        if isinstance(p, dict):
            value = p.get("value") or p.get("id") or p.get("program")
            if value:
                out.append({"value": value,
                            "label": p.get("label") or p.get("name") or value})
        elif isinstance(p, str) and p:
            out.append({"value": p, "label": p})
    return out


def program_values(options):
    """Just the acceptable program values, as a set."""
    return {p["value"] for p in published_programs(options)}


def programs_required_for(options, source):
    """Must `lmi_programs` be sent when attesting under this source?

    True only for `required_with_self_attestation_assistance_programs` AND the
    assistance source. That one published value carries both halves of the NJ
    rule - required on assistance, forbidden on income - so neither half is
    written here as a market-specific branch.
    """
    if programs_rule(options) != PROGRAMS_REQUIRED_WITH_ASSISTANCE:
        return False
    return str(source or "") == SOURCE_ASSISTANCE_PROGRAMS


def is_assistance_source(source):
    """Is this source type the assistance-programs route?

    Perch's own vocabulary decides, not a market name. The UI needs this to
    tell two silent cases apart: a market that publishes assistance programs
    to pick from, and one that accepts the assistance route but publishes
    none (`lmi_programs: none`, `programs: []`). Both render no picker; only
    the second needs the rep told that nothing further is required, and
    saying so on the INCOME route would be nonsense.
    """
    return str(source or "") == SOURCE_ASSISTANCE_PROGRAMS


def programs_allowed_for(options, source):
    """May `lmi_programs` be sent at all when attesting under this source?

    `none` forbids it outright - Maryland, on either route. So does
    `derived_from_proof_doc`: Minnesota derives the program from the proof
    document submitted in the step before, and sending one would assert
    something UBS did not establish.

    `optional` permits it. `required_with_..._programs` permits it only on the
    source it is named for - sending programs alongside an income attestation
    is not optional there, it is wrong.
    """
    rule = programs_rule(options)
    if rule in ("", PROGRAMS_NONE, PROGRAMS_DERIVED_FROM_PROOF_DOC):
        return False
    if rule == PROGRAMS_REQUIRED_WITH_ASSISTANCE:
        return programs_required_for(options, source)
    return True              # `optional`, and any future permissive value


def sends_status(options):
    """True when `status` must be sent. Empty published list means omit it."""
    return bool(_clean((options or {}).get("status")))


def requires_income_answer(options, chosen=None):
    """Must this attestation carry an answer to the INCOME question?

    True when the sources actually in force include qualifying income - which
    is every route that has ever existed except the one NJ and MD added:

        NY   nothing published      -> True. No source rules at all means the
                                       documented income attestation, which is
                                       what that market has always been.
        VA   [income], required     -> True
        MN   BOTH required          -> True. The assistance half rides along
                                       and does NOT displace the income half.
        NJ/MD  income chosen        -> True
        NJ/MD  assistance chosen    -> False. There is no income question on
                                       that route, so there is no threshold to
                                       show, nothing for the rep to confirm,
                                       and nothing for UBS to stop on.

    THE EMPTY CASE FAILS CLOSED. A market that publishes options naming no
    sources at all, and an unmade choice where one is required, both resolve
    to no sources; the first is read as "the documented income route" and the
    second must be refused by validate() before this is consulted. Callers
    resolve the route FIRST and ask this second, which is the order the
    submission route uses.
    """
    if not selectable_sources(options):
        return True
    return SOURCE_QUALIFYING_INCOME in resolve_sources(options, chosen)


def validate(options, chosen_sources, programs=None):
    """Everything wrong with this selection, in words written for a rep.

    Returns a list, empty when the selection is acceptable. The caller refuses
    the submission on the first message; they are returned together so a test
    can see the whole picture.
    """
    problems = []
    opts = options or {}
    picked = _clean(chosen_sources)
    accepted = selectable_sources(opts)

    if not picked:
        problems.append("Choose how this household qualifies before "
                        "continuing.")
    unknown = [s for s in picked if accepted and s not in accepted]
    if unknown:
        problems.append("That qualification route is not one this market "
                        "accepts.")
    if requires_single_source(opts) and len(picked) > 1:
        problems.append("Only one qualification route can be used for this "
                        "market.")
    required = required_sources(opts)
    missing = [s for s in required if s not in picked]
    if missing:
        problems.append("This market requires every qualification route to "
                        "be attested.")

    supplied = _clean(programs)
    source = picked[0] if picked else None

    if supplied:
        if not programs_allowed_for(opts, source):
            problems.append("This market does not take assistance-program "
                            "details with this qualification route.")
        else:
            acceptable = program_values(opts)
            if acceptable:
                bad = [p for p in supplied if p not in acceptable]
                if bad:
                    problems.append("One of the assistance programs selected "
                                    "is not one this market accepts.")
    elif programs_required_for(opts, source):
        problems.append("Select at least one assistance program for this "
                        "qualification route.")

    return problems
