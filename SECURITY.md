# Security policy

## Supported versions

Security fixes go into the latest release. While Modora is below 1.0, that is the newest `0.x`
series: upgrade to it to get them.

| Version | Supported |
|---|---|
| The latest `0.x` release | yes |
| Older releases | no |

## Reporting a vulnerability

Please report it privately, not in a public issue: on GitHub, open
[Security › Report a vulnerability](https://github.com/BytesRaw/modora/security/advisories/new).

Say which version you use, what an attacker needs (an account, a group, network access) and
what they gain, with the steps or a script that shows it. Test on an installation of your own,
never on somebody else's.

We confirm the report, work on a fix with you in the private advisory, and publish the
advisory with the release that fixes it. We credit you there unless you prefer otherwise.

## What counts

- Reading or changing records, fields or files beyond the user's access rules, through the web
  client, RPC, REST, reports, exports, the WebSocket or the assistant.
- Bypassing sign-in, two-factor, API key scopes, CSRF protection or rate limits.
- Running code or SQL on the server, or script in another user's browser.
- Reading one database from another on the same server.

By design, and documented: a member of the group *Write scripts* on a server started with
`allow_scripts = true` can do what the server can; an installed module is trusted code; and
the settings of the reverse proxy, PostgreSQL and backups belong to whoever runs the server
(see the [deployment guide](docs/deployment.md)).
