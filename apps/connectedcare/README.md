# Connected Care (claim EOBs and claim details)

**Untested beyond one account.** Built and run on one member account,
with the member picker on All, over about three years of claims. It saved every
claim's details and each original EOB the portal had, and a second run
saved nothing twice.

Saves your **health claim documents** from the Connected Care member portal,
`www.connectedcarehealth.com`. Read-only, part of [PaperPull](../../README.md).
Connected Care's portal runs on Healthx. Its members are in Arizona and
California.

Each claim on the portal's Claims page gives two documents:

- **Original EOB**, the explanation of benefits the plan sent, as the PDF the
  portal keeps. Saved to `EOBs`. Pharmacy claims have none.
- **Claim Details**, the claim's details as the portal shows them, drawn into
  a PDF. Saved to `Claim Details`, for every claim, pharmacy claims included.

Each file name carries the claim number.

## How it works

- Sign in yourself in the window PaperPull opens, and leave it on any page
  of the member portal.
- The app opens **Claims** from the portal's own top menu, pressing only the
  link whose whole label is Claims, and scrolls the table to its end until
  the page says every claim is fetched. Leave the member picker on **All**.
- It reads the Claims table. It checks that the page says it fetched every
  claim, and that the count it gives matches the rows shown.
- For each claim it presses the claim's own number, which opens the claim's
  details on the same page. The Claims link and a claim's number are the
  only things it ever presses. The details
  are drawn into a PDF with nothing able to run, and kept only when they
  carry that claim's number.
- When the page offers an original EOB, the app asks for it from the
  portal's document host, `secure.healthx.com`, at that one address only.
  It keeps the answer only if it is a PDF that carries the claim's number.
  A redirect is never followed.
- The page's "no original EOB" is believed only when the page's own question
  for that claim was answered as a signed-in page answers it. A tab left
  showing Claims after its sign-in ended says "Not Available" even for a
  claim that has an EOB, so the run stops there and asks you to sign in.
- A claim the portal shows no original EOB for is not a failure. One whose
  date of service is more than 120 days past is noted as having none. A
  newer one is asked again on the next run, since an EOB can come later.
- Paying, asking a question about a claim, printing, ID cards, and the
  profile and password pages are all refused.

## What stops a run

- A Claims table that is missing, still loading, or holds a row the app
  does not recognize, or a count that does not match the rows. The list is
  never taken as empty or whole.
- The member picker on one member rather than All.
- A list that changes while a claim is opened. The next run reads it again
  first.
- A sign-in page, or a claim whose page never says whether it has an EOB.
  Each means the sign-in has ended. Sign in again, open Claims, then run
  Resume.
- When the document host refuses one EOB (a redirect, a refusal or a
  sign-in page where the PDF should be), the claims list is read again. If
  it is refused too, the sign-in has ended and the run stops. If it does not
  answer, the run stops and the next run reads it first. If it still reads,
  only that EOB fails and the run goes on.
