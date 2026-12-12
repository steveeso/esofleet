# Claude connector

EsoFleet can be added to Claude as a custom connector. Once it's connected,
any Claude chat (web, desktop or phone) can look up units and parts, and can
change parts and maintenance info after you've seen exactly what will change
and said yes.

Claude acts as an EsoFleet user: whoever signs in during the connect step.
It gets that user's permissions and nothing more, so a view-only login gives
a read-only connector.

## What it can do

**Look things up** (any signed-in user):

| Tool | What it does |
|---|---|
| `find_units` | Search units by number, make, model, serial, plate or type |
| `get_unit` | One unit: its fields, maintenance info, custom fields and linked parts (with each part's crosses and the other units that share it) |
| `find_parts` | Search the parts catalog, crosses included; spaces and dashes are ignored |
| `get_part` | One part, its crosses and every unit it's on |
| `list_categories` | The catalog's part categories |
| `recent_changes` | What the connector has changed lately, newest first |

**Change things**, always in two steps:

1. `preview_changes` takes a list of operations, checks each one against the
   live data and returns a plain summary, any warnings (for example "this
   part is also on units 170 and 171") and a `change_id`. Nothing is saved.
2. `apply_changes` takes that `change_id` and saves it, but only if nothing
   it touches has changed since the preview, the preview is under 30 minutes
   old, and the same user made it. Before it writes, it saves a database
   snapshot in the backup folder, named like the Backup page's snapshots, so
   any change can be undone by restoring that file.

The operations are `create_part`, `update_part`, `add_alternate`,
`remove_alternate`, `link_part`, `unlink_part`, `set_maintenance_info`,
`remove_maintenance_info` and `set_unit_field`. Part changes need the
*catalog.edit* permission; linking parts to units, maintenance info and unit
fields need *equipment.edit*.

`set_unit_field` sets one of a unit's built-in optional fields, such as the
engine serial number, VIN or registration number, with the same checks as
the unit's edit page. If the field is off for that unit, it's turned on.

Parts are shared: editing a part's crosses changes them on every unit that
uses it. To give one unit a different part, unlink the old one and link the
new one. Unlinking never deletes a part from the catalog.

The connector tells Claude to show you the preview and wait for your yes
before applying. Claude's own connector settings can also ask before any
tool runs.

## Setting it up

The connector lives at `/mcp` on the same site. Claude reaches it from
Anthropic's servers, so the site has to be on the public internet over HTTPS
(a Tailscale-only address won't work).

1. Deploy as usual. The new tables are created by `flask --app app init-db`,
   which the normal update already runs.
2. If the app sits behind a reverse proxy, set `FLEET_PUBLIC_URL` to the
   site's public address, e.g. `FLEET_PUBLIC_URL=https://fleet.example.com`,
   so the sign-in links Claude is given point at the right place. Without it
   the app uses the address each request arrived on.
3. Optional but recommended: make a separate EsoFleet login for Claude with
   the editor role, so changes it makes are easy to tell apart and you can
   turn it off without touching your own account.
4. In Claude, open **Settings → Connectors → Add custom connector**, give it
   a name and the URL `https://<your site>/mcp`. Leave the OAuth client ID
   and secret empty.
5. Press **Connect**. Claude opens EsoFleet's sign-in page; sign in as the
   user Claude should act as, then press **Allow** on the next page.

## Seeing and ending connections

The **Claude** link in the header (`/auth/connections`) lists every Claude
connection made with your login, when each was last used, and the last
changes made through the connector. **End** cuts a connection off at once;
Claude will ask to sign in again next time.

## How the sign-in works

Standard OAuth 2.1 with PKCE, as Claude's connectors expect:

- `/.well-known/oauth-protected-resource` and
  `/.well-known/oauth-authorization-server` describe the endpoints.
- `/oauth/register` lets Claude register itself. Only redirect addresses on
  `claude.ai` or `claude.com` (HTTPS) or `localhost` are accepted, so a
  registered client can't send sign-in codes anywhere else.
- `/oauth/authorize` needs you to be signed in to EsoFleet and to press
  Allow. Codes last 5 minutes and work once.
- `/oauth/token` hands out access tokens (1 hour) and refresh tokens
  (90 days, replaced on every use). Only SHA-256 hashes of tokens are
  stored. `/oauth/revoke` ends a token.

Your EsoFleet password is only ever typed on EsoFleet's own sign-in page;
Claude never sees it.
