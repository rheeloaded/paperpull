# What do you see?

You can say **“I don't know” to every question**. There's no need to try
something risky. Describe the controls, never the values. Once your
provider appears in PaperPull, [Record steps](../testing-a-provider.md#sign-in)
can help. Start after sign-in and stop after one ordinary trip to an
already read document. [Check the recording](../testing-a-provider.md#check-the-recording)
and remove or hide anything private before attaching it to the provider's
issue. Where you can't tell, leave the answer unknown.

| Question | What to notice during that trip |
| --- | --- |
| Is there a Download PDF button? | Look at one row. Say whether a file arrived when you used it. |
| Are documents split by year? | Look above the list for a year menu. |
| Is there a Next page button? | Look below the list. Say if you see More or just scroll instead. |
| Does opening a document create another tab? | Watch the tabs when you open a familiar document. |
| Is Print the only way to save it? | Look for Print or a receipt view. Don't print anything. |
| How many accounts can you choose from? | Say one or several. Stay on one and leave out the labels. |
| Does opening a message mark it read? | Describe only a change you already know about. Never try it on an unread message. Recording cannot prove this safe. |

## For the assistant

Use [the generator](../../tools/new_app.py) with the public company name,
two-letter country, public front page host first and any other **verified
public** document hosts. No addresses with paths or personal subdomains.
Choose the panel group from [the cards](../../gui/providers.json). For
example, from the checkout using its Python, with invented inputs,

```
python tools/new_app.py "Cedar Harbor" CA www.cedar.example docs.cedar.example --group bills --years yes --pdf yes --accounts one
```

In row order the options are `--pdf`, `--years`, `--pages`, `--new-tab`,
`--print-only`, `--accounts` and `--marks-read`. Use `yes` or `no`,
`one` or `many` for accounts. Omit unknowns. The answers select reading
only. See [the catalog](../app-patterns.md#representative-starting-points)
and its [data](../app-patterns.json). Use the first applicable row.

| Observation | Pattern to investigate | One example |
| --- | --- | --- |
| Marks read | Defer unread messages. Study avoiding message presses, never assume even a direct link is safe. | [ing](../../apps/ing) |
| Print only | Print a page | [costco](../../apps/costco) |
| Another tab | New tab or popup | [wellsfargo](../../apps/wellsfargo) |
| PDF button | Browser download, only a hypothesis until observed | [marcus](../../apps/marcus) |
| Next page | Next page or offset | [starlink](../../apps/starlink) |
| Several accounts | Several accounts or cards | [ing](../../apps/ing) |
| Year menu or still unknown | Year or date bounds if seen. Otherwise start on the open page and study refusal on an unclear list. | [marcus](../../apps/marcus) |

Keep all observed year, page and account constraints, even when another
row selects the example. Unexpected behavior or a shared portal brand
doesn't prove a route. If local evidence contradicts the guess, replace
the choice in the checkpoint. For example, a confirmed JSON list with
offsets and files fetched inside the page suggests [dkb](../../apps/dkb).
Read only the matching entries and one example at a time. Never rerun
generation over work in progress.
