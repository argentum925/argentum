DigiByte Core
=============

Intro
-----
DigiByte is a free open source peer-to-peer electronic cash system that is
completely decentralized, without the need for a central server or trusted
parties.  Users hold the crypto keys to their own money and transact directly
with each other, with the help of a P2P network to check for double-spending.


Setup
-----
Unpack the files into a directory and run digibyte-qt.exe.

DigiByte Core is the original DigiByte client and it builds the backbone of the network.
However, it downloads and stores the entire history of DigiByte transactions;
depending on the speed of your computer and network connection, the synchronization
process can take anywhere from a few hours to a day or more.

See the digibyte wiki at:
  https://en.digibyte.it/wiki/Main_Page
for more help and information.
Upgrading from Argentum 4.14.x
------------------------------
On Windows this wallet and the 4.14.x wallet store their settings under the
same registry location. The first start of the new wallet imports those
settings (a full backup is written to guisettings.migrate.bak in the data
directory; nothing is deleted). Running the 4.14.x wallet again after the
new one has been used is not supported: both programs write the same
registry keys and data directory, and the old client may misread what the
new one wrote. Finish migrating, then retire the old install.
