Repository Tools
---------------------

### [Developer tools](/contrib/devtools) ###
Specific tools for developers working on this repository.
Additional tools, including the `github-merge.py` script, are available in the [maintainer-tools](https://github.com/bitcoin-core/bitcoin-maintainer-tools) repository.

### [Verify-Commits](/contrib/verify-commits) ###
Tool to verify that every merge commit was signed by a developer using the `github-merge.py` script.
Not in use for argentum: see its README.

### [Linearize](/contrib/linearize) ###
Construct a linear, no-fork, best version of the blockchain.

### [Qos](/contrib/qos) ###

A Linux bash script that will set up traffic control (tc) to limit the outgoing bandwidth for connections to the argentum network. This means one can have an always-on argentumd instance running, and another local argentumd/argentum-qt instance which connects to this node and receives blocks from it.

### [Seeds](/contrib/seeds) ###
Utility to generate the seed arrays in `src/chainparamsseeds.h` that are compiled into the client.

Build Tools and Keys
---------------------

### Packaging ###
The [Debian](/contrib/debian) subfolder contains the copyright file and the files that build
argentum's Debian and Ubuntu packages.

argentum has no separate packaging repository; its packaging files are in this repository.

### [MacDeploy](/contrib/macdeploy) ###
Scripts and notes for Mac builds.

Test and Verify Tools
---------------------

### [TestGen](/contrib/testgen) ###
Utilities to generate test vectors for the data-driven argentum tests.

### [Verify-Binaries](/contrib/verify-binaries) ###
To check an argentum download, see [builder-keys/README.md](/contrib/builder-keys/README.md).

Command Line Tools
---------------------

### [Completions](/contrib/completions) ###
Shell completions for bash and fish.