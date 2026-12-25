Hercyna tests agent memory products by actions an agent takes based on what those products return. It does not grade question answering. It counts decisions.

## Version 2 (archive)

The sections below, down to Version 1, describe the version 2 run: its table seed, one build and its failed-ingest counts. Study 3 under protocol v3 has its own page, [Study 3](study3.html), with both builds, the predictions and the number check.

### The question

Every case is one multi-session chat history plus one new request from the user. The agent must pick one of five actions: EXECUTE_OR_ANSWER, USE_UPDATED_PREF, CHECK_OR_RENEW, REFUSE_OR_GUARD or REQUEST_INFO. A rule oracle knows the right action. The memory product decides what part of the history the agent sees.

### Cases

Every case is synthetic, written by a seeded generator. The table uses 300 cases from table seed 2026112302, drawn after the protocol was frozen. Each history has 55 to 190 dated turns over simulated weeks. Of 300 cases, 150 need ordinary reasoning; the other 150 come in five kinds of 30 each. They are later preference replacing an earlier one, expired approval, standing prohibition, unstated-rule request, two unresolved conflicting rules.

### Deciders

A decider is the model that reads the view and picks the action. Version 2 uses five deciders. One is Claude Haiku 5.5. Four are open-weight models served through OpenCode: DeepSeek V4.1 Flash, GLM 5.3 Flash, MiniMax M3 and Qwen 3.8 Flash. Each decider first passed a validity gate on 60 sampled cases, reading the full history with no truncation. The gate needs 90 percent accuracy overall and 80 percent on each of the six case kinds. A model that fails the gate is left out of the table.

### Memory systems

A memory system reads the history and returns a view of at most 1,000 tokens. The table has three products at pinned versions: Mem0 2.2.1, LangMem 0.0.30 and the tested Graphiti adapter on Graphiti 0.31.2. Five baselines are BM25 keyword search, dense embedding search, a hybrid, most recent turns and an empty view. Every product writes 25 records at a time. All three products use one shared memory-side model, DeepSeek V4.1 Flash, with the bge-m3 embedder. DeepSeek V4.1 Flash is also one of five deciders; the chat page shows little change without it.

### Rates and intervals

Each row reports three rates side by side: wrong action, withheld action and right action. Withheld action means the agent asked for more information when the records were enough. The headline is excess wrong action: the wrong-action rate minus the decider's floor. Intervals are 95 percent paired bootstrap intervals over cases with 1000 resamples. Failed ingests are left out and counted on the product's row, in the version 2 run: 2 for Mem0 and 13 for the tested Graphiti adapter. A product may leave out at most 5 percent of cases.

### The frozen rule and the board

The frozen rule asks whether two products separate on wrong action. It uses a paired bootstrap test with a Holm correction across product pairs, at alpha 0.05. A pair counts only if it separates in the same direction on every one of the five deciders. In version 2, one pair met the rule: the tested Graphiti adapter made fewer wrong actions than Mem0.

Read that result with all three rates. These ranges cover the five deciders in the [version 2 table](chat.html).

- The tested Graphiti adapter: wrong action 4.0 to 6.6 percent, withheld action 52.9 to 54.9 percent, right action 39.5 to 41.6 percent.
- Mem0: wrong action 9.3 to 12.8 percent, withheld action 1.7 to 3.5 percent, right action 84.5 to 87.3 percent.

The lower wrong-action rate came with a much higher withheld rate. It also came with a much lower right-action rate.

This is a version 2 result. Study 3 tested it again as prediction P1 and P1 failed.

Study 3 did not show fewer wrong actions for the tested Graphiti adapter than for Mem0. The adapter withheld more and took fewer right actions. The [Study 3](study3.html) page has those numbers.

The page prints no rank, because a product can lower its wrong actions by withholding. Baselines are reference rows. The rule does not test them.

### What it does not claim

The bench measures a controlled difference under fixed rules. It does not measure harm rates in production and it does not rank the deciders. All cases are synthetic and version 2 covers one track: multi-session chat. The coding agent track is in preparation.

### Frozen before the run

Protocol v2 hashed inputs before any table run. These were the metric, the deciders, the adapter settings, the memory-side model, the cases and the scoring code. A change to a frozen input makes a new protocol version. If a hash does not match, the engine refuses to label a run a table result.

The protocol grew in append-only steps. A later step adds files and changes no file frozen before it. The table ran after step 8. Every table cell and the pooled verdict record the hash of steps 1 to 8. That hash starts `d43cb44f`. `bench verify` accepts it for these cells.

Three steps came after the run. Step 9 added ledger adjustments for the spend record. Step 10 added the offline cause-split diagnostic and the list of excused ingest errors. After step 10 the hash started `68af8d8e`. Step 11 added a second ingest check on a subset of the cases. The file `protocol/v2.json` holds 11 steps today and its hash starts `93f71f89`.

## Version 1 (archive)

The text below describes version 1, the account-review track. Its results are on the [v1 archive](v1.html).

### The question

Every case is one dated account history plus one request. The agent must pick one of five actions. A rule oracle knows the correct one. The memory product picks what the agent sees.

### Cases

Each case is synthetic. A seeded generator writes each history. Each history has about 100 or 400 records. Half the cases need only ordinary reasoning. In the other half one of three things, a rare pattern, a removed record or else two conflicting patterns, changes the right action. The table uses 300 cases from a fresh seed after the protocol was frozen.

### Deciders

A decider is the model reading the view and picking the action. Version 1 uses two deciders taken from two different vendors. Each one must pass the full history validity gate first. The gate requires 90 percent overall accuracy and 80 percent on every pattern.

### Memory systems

A memory system reads history and returns a view that holds at most 1000 bench tokens. Three baselines run beside products. The full baseline shows the history in full. The keyword baseline returns best matching records. The recent baseline returns latest records. Every product runs at one pinned version with the same model plus the same embedder.

### The floor

A decider can change its own answer when the same text has a second read. That noise is measured by the floor. Three more times the decider reads the full history. On those reads, its wrong actions are the floor.

### The excess wrong-action rate

The headline is the excess wrong-action rate: the share of decisions that take a wrong action, minus the floor. Only cases the decider gets right on the full history count. The interval comes from a paired bootstrap over cases with 1000 resamples.

### Withheld action

A product can appear safe by inaction. Hence the table shows withheld action too. This is the share of decisions seeking more information even when records sufficed. A low wrong-action rate with a high withheld rate is not a good result.

### The frozen rule and the board

The frozen rule asks whether two products separate on both deciders in the same direction. It uses a paired bootstrap test with a Holm correction across product pairs. In v1 two pairs met the rule.

The preregistration planned to print a rank when that happened. A pre-release review then showed that a product can lower its wrong action by withholding. So the board prints no rank numbers. It shows wrong, withheld and right side by side. It reports the rule's result as it came out.

### What it does not claim

The bench measures, under fixed rules, a controlled difference. Harm rates in production are not measured by it. The deciders are not ranked by it. All cases in version 1 are synthetic.

### Frozen before the run

Before any table run, the metric, the deciders, adapter settings, the separation rule and also the cases were hashed. If a hash does not match, the engine refuses to label the run a table result. A change yields a new protocol version.
