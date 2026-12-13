# Talent Market Scout

A human-in-the-loop LangGraph agent that turns a hiring request ("Data Analyst, Bangalore") into a market brief built from real job postings.

Full documentation is written in Phase 13.

## Architecture

The agent is a LangGraph `StateGraph`. Dashed edges are conditional. Sufficiency is checked twice:
after fetching (`collect`: are there enough postings?) and after the relevance check
(`merge_analysis`: are enough of them relevant?). Either can trigger `broaden`, at most twice in
total; a broadened pass only sends new postings to the model. This diagram is generated from the
compiled graph (`docs/graph.mmd`).

```mermaid
---
config:
  flowchart:
    curve: linear
---
graph TD;
	__start__([<p>__start__</p>]):::first
	load_preferences(load_preferences)
	intake(intake)
	clarify(clarify)
	plan(plan)
	review_plan(review_plan)
	fetch_agent(fetch_agent)
	tools(tools<hr/><small><em>__tools = search_jobs</em></small>)
	collect(collect)
	broaden(broaden)
	mark_insufficient(mark_insufficient)
	analyse_batch(analyse_batch)
	merge_analysis(merge_analysis)
	compute_facts(compute_facts)
	write_brief(write_brief)
	finalize(finalize)
	save_preferences(save_preferences)
	__end__([<p>__end__</p>]):::last
	__start__ --> load_preferences;
	analyse_batch --> merge_analysis;
	broaden --> fetch_agent;
	clarify --> intake;
	collect -.-> analyse_batch;
	collect -.-> broaden;
	collect -.-> mark_insufficient;
	collect -.-> merge_analysis;
	compute_facts --> write_brief;
	fetch_agent -.-> collect;
	fetch_agent -.-> tools;
	finalize --> save_preferences;
	intake -.-> clarify;
	intake -.-> compute_facts;
	intake -.-> plan;
	load_preferences --> intake;
	mark_insufficient -.-> analyse_batch;
	mark_insufficient -.-> merge_analysis;
	merge_analysis -.-> broaden;
	merge_analysis -.-> compute_facts;
	merge_analysis -.-> mark_insufficient;
	plan -.-> fetch_agent;
	plan -.-> review_plan;
	review_plan --> fetch_agent;
	tools --> fetch_agent;
	write_brief --> finalize;
	save_preferences --> __end__;
	classDef default fill:#f2f0ff,line-height:1.2
	classDef first fill-opacity:0
	classDef last fill:#bfb6fc
```
