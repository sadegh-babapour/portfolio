"""/privacy and /terms, served as static HTML (app/pages/static_site.py).

The text is data: edit a section here and the page follows. Update the page's "Last updated"
date whenever its wording changes.
"""
from __future__ import annotations

from html import escape

from fastapi import Request
from nicegui import app as fastapi_app

from app.pages.static_site import render_page

PRIVACY_UPDATED = 'September 2, 2026'
PRIVACY_SECTIONS = [   (   'What this site collects',
        (   'Public browsing does not require an account. If you choose Google sign-in, the '
            'portfolio stores your Google account’s stable identifier, verified email address, '
            'display name, local roles, session records, and bounded login events.',
            'The portfolio does not store your Google password, Google access token, or Google '
            'refresh token. Session and login secrets are stored only as digests.',
            'If you use the contact form, the site processes the information you submit and '
            'short-lived anti-abuse data needed to verify and deliver the message.',
            'The site counts renders of a fixed list of public pages for operational '
            'reporting. These records contain only the page path and time. They do not contain '
            'an IP address, account or cookie identifier, device fingerprint, referrer, or '
            'query string, and they are not unique-visitor counts.',
            'The Calgary Transit page requests your location only after you choose “Near me.” '
            'Coordinates are used for that nearby-stop request and are not stored by Bizqlab. '
            'If you are signed in and save a stop, the site stores only that transit stop '
            'identifier with your local account.')),
    (   'Why the data is used',
        (   'Identity data creates and secures your local account, unlocks Project Lab '
            'material, supports sign-out and reviewed account-deletion requests, and helps '
            'investigate authentication failures or abuse.',
            'The site does not sell personal information or use Google identity data for '
            'advertising.')),
    (   'Service providers and retention',
        (   'Google provides authentication. Railway hosts the application and PostgreSQL. '
            'Cloudflare Turnstile provides contact-form bot defense, and Resend delivers '
            'contact email. Each provider processes limited data under its own terms.',
            'Login attempts expire after approximately 10 minutes, application sessions after '
            'approximately 12 hours, and bounded authentication events after approximately 90 '
            'days. Anonymous page-render records are also deleted after approximately 90 days. '
            'Account identity records remain until a verified removal request is completed. '
            'Saved stop identifiers remain until you remove them or the associated account is '
            'deleted.')),
    (   'Your choices',
        (   'You can browse the public portfolio without signing in. Signed-in users can sign '
            'out from the Account page. Account deletion and other privacy requests use the '
            'verified Contact workflow; Bizqlab responds within three business days.',))]

TERMS_UPDATED = 'December 2, 2026'
TERMS_SECTIONS = [   (   'About this site',
        (   "This site shows Bizqlab's work and describes the services it offers. Project "
            'descriptions, demonstrations, datasets and build notes are provided for '
            'information and may change as the work evolves. Any paid work is agreed '
            'separately, in writing.',)),
    (   'Accounts and acceptable use',
        (   'Google sign-in creates a local registered-user account on first use. You are '
            'responsible for access to the Google account you use. Do not attempt to bypass '
            'access controls, disrupt the service, automate abusive traffic, or misuse contact '
            'and account features.',
            'Access may be limited or revoked to protect the portfolio, its users, or its '
            'infrastructure.')),
    (   'Data and external services',
        (   'Third-party and public data remains subject to its source licence and '
            'attribution. Live demonstrations can be delayed, incomplete, or unavailable and '
            'must not be relied on for travel, safety, financial, or legal decisions.',
            'Links and integrations operated by Google, Calgary, Railway, Cloudflare, Resend, '
            'map providers, or other third parties are governed by their own terms.')),
    (   'No warranty',
        (   'The site is provided as available without a promise that every demonstration will '
            'be uninterrupted or error-free. Nothing on the site creates a client, employment, '
            'advisory, or other professional relationship.',)),
    ('Questions', ('Questions about these terms can be sent through the Contact page.',))]


def legal_body(title: str, updated: str, sections) -> str:
    parts = [f'<article class="sp-wrap sp-legal"><h1>{escape(title)}</h1>'
             f'<p class="sp-updated">Last updated: {escape(updated)}</p>']
    for heading, paragraphs in sections:
        parts.append(f"<section><h2>{escape(heading)}</h2>")
        parts.extend(f"<p>{escape(paragraph)}</p>" for paragraph in paragraphs)
        parts.append("</section>")
    parts.append("</article>")
    return "".join(parts)


@fastapi_app.get("/privacy", include_in_schema=False)
def privacy(request: Request):
    return render_page(
        request, title="Privacy",
        description="What Bizqlab collects, why, who processes it, how long it is kept, and your choices.",
        body=legal_body("Privacy", PRIVACY_UPDATED, PRIVACY_SECTIONS),
    )


@fastapi_app.get("/terms", include_in_schema=False)
def terms(request: Request):
    return render_page(
        request, title="Terms",
        description="Terms for using bizqlab.com: what the site is, acceptable use, external data and warranty.",
        body=legal_body("Terms", TERMS_UPDATED, TERMS_SECTIONS),
    )
