# Netr — Founding Engineer take-home

You have 4 days. Use any AI tools you like, and send us the chat logs
along with your work.

## Part 1: Get the data

Pick any one brand on Zepto. Write code that collects Zepto's search
results for the 3 Bengaluru addresses and 10 keywords below, and give us
the data in the format under "Send us". Don't just drive a real browser.
Find the endpoints the platform itself calls, and call them directly. It
has to be your code pulling the data, not copied by hand. Use any
account and as many requests as you need.

Addresses:

1.  Koramangala 5th Block, 560095

2.  Whitefield (ITPL Main Road), 560066

3.  Yelahanka New Town, 560064

Keywords: protein bar, peanut butter, greek yogurt, cold coffee, energy
drink, dark chocolate, muesli, ice cream, chips, paneer

Send us:

1.  A CSV with these columns: locality, keyword, position, product,
    > brand, sponsored (yes/no), price, in stock, units available (if
    > you can find them), store_id, crawled_at.

2.  Your code, plus a few of the raw responses you saved.

3.  Half a page on how you got the data, and how you checked it is
    > right.

Plus points: build it the way you'd run a real crawl every day. In your
half page, tell us what you ran into and what you did about it, for
example rate limits and retries, logins and sessions, bot checks, and
setting the delivery location. Also tell us what you couldn't get, and
why.

## Part 2: Build the pipeline, end to end

In this folder is quickshelf_mock.py, a fake quick-commerce platform
that runs on your laptop (python quickshelf_mock.py, Python 3.10+, no
installs). It serves 14 days of search results and stock for a set of
stores and keywords. Its API is described in QUICKSHELF_API.md. It
misbehaves the way real platforms do.

Build what Peakfuel's brand manager needs, each piece feeding the next:

1.  **Crawler.** Get all the data. If we stop it halfway and start it
    > again, it must carry on from where it stopped.

2.  **Storage.** Put the crawl somewhere the rest of your system reads
    > from. Your choice of what and how.

3.  **Checks.** Before anything is shown, decide whether the data can be
    > trusted, and say what was and wasn't measured.

4.  **The page.** A brand manager opens this every morning. Build the
    > one page they need.

5.  **Ask-box.** An AI chat assistant on the page. The brand manager
    > types questions in plain English, like "how did we do on protein
    > bar this week?", and it answers from your data. Show us how you
    > know its answers are right.

How you build each piece is up to you. We care as much about the choices
you make, and why, as about the code.

Any stack, any AI model. Read the model key from an environment variable
so we can run it with ours.

## What to send

- The Part 1 CSV, code and half-page.

- A repo or zip for Part 2 that runs with the commands in your README.

- A README covering: how to run it; the main choices you made and why;
  > what you chose to leave out; what you'd change to run this every
  > night for 40 stores × 150 keywords × 4 times a day; and where you
  > disagreed with the AI's code.

- Your AI chat logs.

Reply to the email with a link (GitHub, or a Drive zip shared with
[<u>jai@trynetr.com</u>](mailto:jai@trynetr.com)).

## What happens next

We run your code, kill and restart your crawler, and ask your ask-box
our own questions. Shortlisted candidates get a 30-minute call with Jai,
including a short live build on screen share.
