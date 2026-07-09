# Seeds

Utility to generate the fixed-seed list that is compiled into the client
(see [src/chainparamsseeds.h](/src/chainparamsseeds.h) and other utilities in [contrib/seeds](/contrib/seeds)).

argentum has no DNS seeder; the fixed seeds are gathered by probing live mainnet
nodes (TCP :13580). `nodes_main.txt` holds the verified-live nodes,
`nodes_main_manual.txt` holds optional manually-verified additions, and testnet
is a fresh launch with no fixed seeds (`nodes_test.txt`).

After updating the node lists, regenerate the header from the `/contrib/seeds`
directory:

```
cat nodes_main_manual.txt >> nodes_main.txt
python3 generate-seeds.py . > ../../src/chainparamsseeds.h
```

`makeseeds.py` (crawler-output filter) and `asmap.py` are retained for use once
a seeder/crawler exists. Before using `makeseeds.py`, update `PATTERN_AGENT` to
include the current version, and remove old versions as necessary (at a minimum
when GetDesirableServiceFlags changes its default return value, as those are the
services which seeds are added to addrman with).

## Dependencies

Ubuntu, Debian:

    sudo apt-get install python3-dnspython

and/or for other operating systems:

    pip install dnspython

See https://dnspython.readthedocs.io/en/latest/installation.html for more information.
