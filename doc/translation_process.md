> ⚠️ **Not yet reviewed for argentum.** Only branding has been updated in this document; its argentum-specific details (versions, dependencies, paths, endpoints, etc.) have not yet been thoroughly reviewed for accuracy.

Translations
============

The argentum project has been designed to support multiple localisations. This makes adding new phrases, and completely new languages easily achievable. For managing all application translations, argentum makes use of the Transifex online translation management tool.

### Helping to translate (using Transifex)
Transifex is setup to monitor the GitHub repo for updates, and when code containing new translations is found, Transifex will process any changes. It may take several hours after a pull-request has been merged, to appear in the Transifex web interface.

Multiple language support is critical in assisting argentum’s global adoption, and growth. One of argentum’s greatest strengths is cross-border money transfers, any help making that easier is greatly appreciated.

An argentum Transifex project has not yet been created; this section will be updated at the network upgrade.

### Writing code with translations
We use automated scripts to help extract translations in both Qt, and non-Qt source files. It is rarely necessary to manually edit the files in `src/qt/locale/`. The translation source files must adhere to the following format:
`digibyte_xx_YY.ts or digibyte_xx.ts`

`src/qt/locale/digibyte_en.ts` is treated in a special way. It is used as the source for all other translations. Whenever a string in the source code is changed, this file must be updated to reflect those changes. A custom script is used to extract strings from the non-Qt parts. This script makes use of `gettext`, so make sure that utility is installed (ie, `apt-get install gettext` on Ubuntu/Debian). Once this has been updated, `lupdate` (included in the Qt SDK) is used to update `digibyte_en.ts`.

To automatically regenerate the `digibyte_en.ts` file, run the following commands:
```sh
cd src/
make translate
```

**Example Qt translation**
```cpp
QToolBar *toolbar = addToolBar(tr("Tabs toolbar"));
```

### Creating a pull-request
For general PRs, you shouldn’t include any updates to the translation source files. They will be updated periodically, primarily around pre-releases, allowing time for any new phrases to be translated before public releases. This is also important in avoiding translation related merge conflicts.

When an updated source file is merged into the GitHub repo, Transifex will automatically detect it (although it can take several hours). Once processed, the new strings will show up as "Remaining" in the Transifex web interface and are ready for translators.

To create the pull-request, use the following commands:
```
git add src/qt/digibytestrings.cpp src/qt/locale/digibyte_en.ts
git commit
```

### Creating a Transifex account
Visit the [Transifex Signup](https://www.transifex.com/signup/) page to create an account. Take note of your username and password, as they will be required to configure the command-line tool.

### Installing the Transifex client command-line tool
The client is used to fetch updated translations. If you are having problems, or need more details, see [https://github.com/transifex/cli](https://github.com/transifex/cli)

`curl -o- https://raw.githubusercontent.com/transifex/cli/master/install.sh | bash`

The current client is the Go-based `tx` CLI, which authenticates with a Transifex API token (it will prompt for one on first use); the older Python `transifex-client` and its username/password `~/.transifexrc` format are superseded.

The Transifex project config file is included as part of the repo. It can be found at `.tx/config`. Note: it is currently the inherited DigiByte configuration and must be repointed once an argentum Transifex project exists.

### Synchronising translations

To assist in updating translations, a helper script is available in the [maintainer-tools repo](https://github.com/bitcoin-core/bitcoin-maintainer-tools). To use it and commit the result, simply do:

```
python3 ../bitcoin-maintainer-tools/update-translations.py
git commit -a
```

**Do not directly download translations** one by one from the Transifex website, as we do a few post-processing steps before committing the translations.

### Handling Plurals (in source files)
When new plurals are added to the source file, it's important to do the following steps:

1. Open `digibyte_en.ts` in Qt Linguist (included in the Qt SDK)
2. Search for `%n`, which will take you to the parts in the translation that use plurals
3. Look for empty `English Translation (Singular)` and `English Translation (Plural)` fields
4. Add the appropriate strings for the singular and plural form of the base string
5. Mark the item as done (via the green arrow symbol in the toolbar)
6. Repeat from step 2, until all singular and plural forms are in the source file
7. Save the source file

### Translating a new language
To create a new language template, you will need to edit the languages manifest file `src/qt/digibyte_locale.qrc` and add a new entry. Below is an example of the English language entry.

```xml
<qresource prefix="/translations">
    <file alias="en">locale/digibyte_en.qm</file>
    ...
</qresource>
```

**Note:** that the language translation file **must end in `.qm`** (the compiled extension), and not `.ts`.

### Questions and general assistance

Announcements will be posted during application pre-releases to notify translators to check for updates.
