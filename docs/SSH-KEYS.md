# SSH keys: scripts and AI assistants without your password

From Kinetos OpenEVSE V5 rev 26 you can sign in with your SSH key instead of the web password,
as you do on a server. The wallbox only stores the public key. Nobody has to type, store or pass
on the password.

No firmware image contains a key. As long as you have not added one, the feature is off.

## Set it up (once)

1. You have no SSH key yet? `ssh-keygen -t ed25519`
2. Show the public key: `cat ~/.ssh/id_ed25519.pub`
3. Open the wallbox in the browser, sign in, go to **Settings > Web server > SSH keys**, paste the
   line and press **Add key**. The section appears once a web password is set.

Then use `tools/kinetos_box.py` from the repository (needs Python 3.8+):

    python3 kinetos_box.py 192.168.1.50 status
    python3 kinetos_box.py 192.168.1.50 get /config
    python3 kinetos_box.py 192.168.1.50 update firmware.bin

Instead of steps 2 and 3 you can run `python3 kinetos_box.py 192.168.1.50 copy-id`. Like
`ssh-copy-id`, it asks for the password once and adds your key.

`ssh-ed25519` and `ecdsa-sha2-nistp256` keys work, also from ssh-agent and with a passphrase. RSA
keys do not. Up to eight keys fit. Signing in with the `ssh` program itself is not possible: the
wallbox has no shell, the key signs web requests.

## What a key can do

The same as your web password: read, change settings, control charging, install firmware, add and
remove keys. Give each computer or assistant its own key, so that you can remove one without
touching the others.

## For AI assistants

Tell your assistant where `kinetos_box.py` is and the address of the wallbox, for example:

> My wallbox is at 192.168.1.50. Use `python3 kinetos_box.py 192.168.1.50` to talk to it, see
> `--help`. It signs in with my SSH key. Never ask me for the password.

If the assistant runs on another computer, let it show you the public key of that computer and add
it in the browser. Rules for the assistant: never ask for the web password, search for it or read it
from other systems. `update` and `restart` interrupt the wallbox. If a request is refused (401), say
so and do not look for another way in.

## Forgot the web password?

With a key you can set a new one: `python3 kinetos_box.py 192.168.1.50 passwd`. Enter it afterwards
in evcc and other programs that use the wallbox.

## Remove a key

Settings > Web server > SSH keys > **Remove**. It stops working at once. A factory reset removes all
keys. Changing the web password does not remove them.

## Protocol

    GET /kinetos/challenge  ->  {"id":"<device>","nonce":"<32 hex digits>"}      404: no key stored

    X-Kinetos-Auth: <nonce>:<hash>:<signature>

- `hash`: SHA-256 of the request body in hex, of the image itself for a multipart upload to
  `/update`. An empty body has a hash, too.
- `signature`: output of `ssh-keygen -Y sign -n kinetos` without its first and last line, in one
  line. Signed are six lines, each ending with a line feed: `kinetos-key-v1`, device id, nonce,
  method, path (with the query string), hash.
- A nonce works once and for 30 seconds.
- Keys: `GET`, `POST {"key":"<line of the .pub file>"}` and `DELETE {"fingerprint":"SHA256:..."}` on
  /kinetos/keys.

With nothing but a shell:

    BOX=http://192.168.1.50; URL=/status
    C=$(curl -s $BOX/kinetos/challenge); f(){ echo "$C" | sed "s/.*\"$1\": *\"\([^\"]*\)\".*/\1/"; }
    HASH=$(printf '' | openssl sha256 | sed 's/.* //')
    SIG=$(printf 'kinetos-key-v1\n%s\n%s\nGET\n%s\n%s\n' "$(f id)" "$(f nonce)" $URL $HASH |
          ssh-keygen -Y sign -q -n kinetos -f ~/.ssh/id_ed25519 | sed '1d;$d' | tr -d '\n')
    curl -s -H "X-Kinetos-Auth: $(f nonce):$HASH:$SIG" $BOX$URL

The signature protects against a stolen password, replayed requests and a swapped image. Plain HTTP
still lets others in your network read the answers; switch on HTTPS if that matters to you.
