# The web app: what a customer sees, and why

A support agent that works but cannot be watched is hard to trust. A customer wants to know what it is doing and when money is about to move. A reviewer wants to know why it said what it said. So the web app shows its work: every step, every source and every check, in the same window as the conversation.

This page walks through the app in the order a customer meets it. The screenshots were taken on 29 Nov 2026 from the app running locally, with the same seeded customers as the live demo. Nothing in them is real customer data; the PINs are demo data, shown on purpose.

- [1. The landing page: pick a customer](#1-the-landing-page-pick-a-customer)
- [2. An answer, with its steps and its source](#2-an-answer-with-its-steps-and-its-source)
- [3. The verification card: proving who you are](#3-the-verification-card-proving-who-you-are)
- [4. The read-back card: nothing moves without a yes](#4-the-read-back-card-nothing-moves-without-a-yes)
- [5. The inspector drawer: why it did what it did](#5-the-inspector-drawer-why-it-did-what-it-did)
- [6. Voice: the same conversation, spoken](#6-voice-the-same-conversation-spoken)
- [7. Smaller things that help](#7-smaller-things-that-help)

## 1. The landing page: pick a customer

**The problem:** a reviewer has no account at a fictional company, so they need ready-made customers to play.

**What you see:** the demo first asks for the access code sent with the invitation. Then a table of seeded customers, each set up to try a different rule: name and role, what to try, plan and status, account ID, and PIN with a copy button.
- **Start** (one per customer; the first row says "Start as Natasha") opens the chat in a new tab, with that customer's name and account ID already on the verification card.
- **Start a conversation** opens the chat with no customer picked.
- Either way, nobody is verified until the PIN is entered in the verification card.

![The landing page: a table of seeded customers with plan, account ID, PIN and a Start button each](images/web-app/landing.png)

## 2. An answer, with its steps and its source

**The problem:** a chat answer on its own gives no way to tell a checked fact from a guess.

**What you see:**
- **The step trail.** While the agent works, a live line shows the current step. When it finishes, the line folds into a one-line summary, here "5 steps, 8.1 s · Answered". Click it to open each step.
- **The answer is held until it is checked.** The text appears only after a second check (the grounding check) confirms each claim against the help articles.
- **The source.** A pill under the answer links to the exact help article section it came from.
- **The input bar** says what the agent will and won't do: "Answers come only from Quillstack help articles. Actions need your clear yes."

Here the customer is not verified, and the agent also offers the verification card under a docs answer that does not need it. This is a known rough edge, shown as it is.

![An answer about error E-SSO-401, its step summary, its source pill and a verification card under it](images/web-app/answer-and-verification-card.png)

## 3. The verification card: proving who you are

**The problem:** an agent that takes actions must know who it is talking to, and a PIN typed into chat would end up in the model's context and the logs.

**What you see:** a card inside the chat with the account ID and a masked support PIN field, an "I don't have my PIN" option and the attempts left (3). The card says it plainly: "Your PIN is checked by our account system. It never appears in the chat or the trace." The PIN goes from the card to the account service, never to the model. Once it passes, the header chip changes from "Not verified" to "Verified as Natasha Romanoff", with "Billing admin · Pro" beside it, and the agent is given more tools.

The card is in the screenshot above, under the answer.

## 4. The read-back card: nothing moves without a yes

**The problem:** a model that can say "refunding $96" could also say "$69", or act on a misunderstood sentence.

**What you see:** before any change, a card that states exactly what will happen: amount, invoice, charge date and the rule that allows it (here the rule's internal name, PRO_WITHIN_LIMITS, labelled "Pro plan refunds"). The card's text is written by code from the account service's answer, not by the model. It expires in 10 minutes, with a countdown. **Confirm refund** or **Cancel**; typing "yes" or "no" works too. After the yes, the card shows "Refund issued" and a receipt line follows.

![The read-back card: refund $96.00 for the charge on 23 November, with invoice, date, rule, a 10-minute countdown and Confirm and Cancel buttons](images/web-app/refund-read-back.png)

## 5. The inspector drawer: why it did what it did

**The problem:** when an answer is right, a reviewer still needs to see why; when it is wrong, they need to see where.

**What you see:** **Inspect** under any reply, or **Inspector** in the header, opens a drawer for that turn. Arrows step between turns.
- **Turn numbers:** total time, time to the first word, estimated cost, tokens, whether the backup model was used, which of the two agent copies served the turn, and the models used.
- **Every step, in order:** each model call and tool call, with its time.
- **The retrieval check (Gate 1):** how well the help articles matched, against the two thresholds, and the verdict. Here: "Matched the error code exactly: strong match, so the agent answered."
- **The grounding check (Gate 2):** every claim the answer makes, each with a tick and the article section that supports it. Here "4 of 4 claims supported".
- **Decisions, and a trace ID to copy** for finding the turn's full trace.

![The inspector on a docs answer: timings, cost and tokens, the steps, the retrieval check with its thresholds, and the grounding check claim by claim](images/web-app/inspector-docs-answer.png)

On the refund's final turn the drawer shows what makes it safe: the turn used no model at all ("Model: none", cost $0.0000). Code checked the account and made the change ("Made the change ... committed"), and the decisions list says "refund committed, changed".

**Demo controls** sit at the bottom of the drawer: two switches that make the next message fail on purpose, a billing tool error or a model rate limit, so a reviewer can watch the failure path. As the drawer says: "Faults can make a call fail; they can never make a change happen."

![The inspector on the refund's final turn: no model used, the account check and the change, the decisions, and the demo fault switches](images/web-app/inspector-refund-and-demo-controls.png)

## 6. Voice: the same conversation, spoken

**The problem:** a voice channel that is a separate bot would need its own rules, and would drift from chat.

**What you see:** the mic button in the input bar turns the bar into a voice dock, in the same conversation. It shows the call state in words ("Listening"), the time left on the call, two live level lines (the agent and you), a caption of what is being said, and **Mute**, **Stop speaking** and **Back to typing**. Spoken questions go to the same agent as chat, so the same checks and the same cards apply; what was said is added to the same thread. If you talk over the agent, its audio stops at once, and the transcript stops at about where you stopped hearing it; the full answer stays one click away.

![The voice dock below the receipt: Listening, time left, agent and caller level lines, a caption, and Mute, Stop speaking and Back to typing](images/web-app/voice-dock.png)

## 7. Smaller things that help

**The problem:** small surprises (a busy service, a message that is too long) erode trust if the app goes quiet about them.

- **New conversation** in the header starts fresh.
- **Light and dark themes**, from the moon button.
- **Plain-language limits:** when the service is busy or a rate limit is hit, a banner above the input bar says what happened and counts down to when to try again (not shown here).
- **A character counter** appears as a message nears the 2,000 character limit.

How the parts behind these screens fit together: [architecture](architecture.md). How the two checks work: [RAG and guardrails](rag-and-guardrails.md).
