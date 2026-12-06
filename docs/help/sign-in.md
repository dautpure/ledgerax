---
title: Signing in
summary: How customers and the platform admin sign in, and what to do when you see no company yet.
section: Getting started
order: 1
screens: [login, accept_invite]
keywords: [login, password, wachtwoord, inloggen, invitation, uitnodiging]
---

# Signing in

## What it is for

Your books hold personal and financial data, so only people the company has
invited can see them. Ledgerax keeps two doors: one for **customers** (you,
your colleagues and your accountant) and one for the **platform admin** who
runs the service. The two never mix: the platform admin cannot open your
books except in a read-only support session that is written to your
activity log.

## How to do it in Ledgerax

### Your first sign-in (after an invitation)

1. Open the e-mail *"You're invited to Ledgerax"* and click the link. It
   works once.
2. Choose a password of at least **12 characters** and click
   **Save password**.
3. You land on the **Dashboard** of the company you were given a role in.
   Check: the company name at the top left is the one you expected.

### Every next time

1. Go to the Ledgerax address and add **`/login`** (staging has its own
   address; ask your admin).
2. Enter your e-mail address and password and click **Sign in**.

### Platform admin

Sign in at **`/platform/`**. Customer logins are refused there, and the
platform admin is sent back to `/platform/` from customer screens.

## What to check

* After signing in, the top bar shows your initials (top right). Click them
  to see your name, e-mail and your role in the active company.
* You see *"You're signed in, but not part of an account yet"*: your login
  exists but nobody gave you a role. Ask your customer admin to add you under
  [Users and access](users-and-access.md), or wait for your
  [request to join](join-requests.md) to be approved.

## Good to know

* Forgot your password? Ask your customer admin to invite you again, or the
  platform admin to set a new one.
* Once Amazon Cognito is switched on, you sign in on the Ledgerax sign-in
  page hosted by Cognito and confirm with a code from an authenticator app.
* **Sign out** is in the menu under your initials.
