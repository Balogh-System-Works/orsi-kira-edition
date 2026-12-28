# O.R.S.I. Kira edition

A bare-bones portable O.R.S.I. for Windows. It runs one local model and gives it eleven file tools. There is no cloud, account, voice, web access, Office, PDF or program execution.

**Kira 1 does not exist yet.** Until she is trained, this edition runs the unchanged base model, Qwen3-VL-4B-Instruct. The research is in [kira-research](https://github.com/Balogh-System-Works/kira-research).

## Use

Run `ORSI.cmd`. The first start asks before it downloads about 3.2 GB. It needs an NVIDIA graphics card for normal speed. Put files into the `workspace` folder and ask about them. The folder button opens it.

| Kira can | Your approval |
| --- | --- |
| Read, list, find, search and check files | Not needed inside `workspace` |
| Edit, write, copy, move and trash files, create folders | Needed every time. You see the exact file first. Enter approves, Esc declines |

* Kira cannot reach files outside `workspace`.
* If a file would be replaced, the question says so in its first line.
* Your yes covers only the content that existed when you were asked.
* Closing the window ends the chat. Its text is not shown again, but `state` keeps records of each run on your computer, and these can contain text from your chats and files. Delete `state` while O.R.S.I. is closed to remove them.

## Limits

* The model remembers 4,096 tokens. The tool descriptions use a large part of that. They are still sent with every request, because the base model needs them. The plan is to [train them in](https://github.com/Balogh-System-Works/kira-research/blob/main/decision.md#fixed-tool-set).
* Text only. Images and attachments are not included.
* English only.
* Not tested on a 4 GB graphics card.

## Development

This is a reduced copy of [O.R.S.I. Desktop](https://github.com/Balogh-System-Works/orsi-desktop) at `e789fdb`. `app/kira` is new. `app/ui` is Desktop's Original look without the other themes. The rest is Desktop's engine without the removed features. Approvals, the executor, the audit journal and the eleven file tools are unchanged copies.

Tests need `pytest`: `python -m pytest --basetemp=.pytest-tmp/run`. They use a scripted model.

Licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md), which also cover Desktop parts that are not in this edition.
