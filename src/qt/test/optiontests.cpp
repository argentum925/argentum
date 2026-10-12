// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <common/args.h>
#include <init.h>
#include <qt/digibyte.h>
#include <qt/guiutil.h>
#include <qt/optionsdialog.h>
#include <qt/test/optiontests.h>
#include <test/util/setup_common.h>

#include <QLabel>
#include <QLineEdit>
#include <QSet>
#include <QSettings>
#include <QTest>

#include <univalue.h>

#include <fstream>

OptionTests::OptionTests(interfaces::Node& node) : m_node(node)
{
    gArgs.LockSettings([&](common::Settings& s) { m_previous_settings = s; });
}

void OptionTests::init()
{
    // reset args
    // arg: drop the one-time migration gate ("gui_migrated") explicitly, then
    // sync the file. The app-level suite runs (and migrates) before this one,
    // so the gate is in this object's construction-time snapshot (and is also
    // written to settings.json on disk); restoring the snapshot alone
    // leaks a closed gate into every case here.
    gArgs.LockSettings([&](common::Settings& s) {
        s = m_previous_settings;
        s.rw_settings.erase("gui_migrated");
    });
    gArgs.WriteSettingsFile();
    gArgs.ClearPathCache();
}

void OptionTests::migrateSettings()
{
    // arg: on Windows the QSettings store may belong to the deployed 4.14.5
    // wallet (case-insensitive registry). The migration must import values
    // WITHOUT deleting the source keys, back the store up first, and run only
    // once. The earlier behavior (clear the source keys) stripped the
    // old wallet's configuration and must not come back.
    QSettings settings;
    settings.setValue("nDatabaseCache", 600);
    settings.setValue("nThreadsScriptVerif", 12);
    settings.setValue("fUseUPnP", false);
    settings.setValue("fListen", false);
    settings.setValue("bPrune", true);
    settings.setValue("nPruneSize", 3);
    settings.setValue("fUseProxy", true);
    settings.setValue("addrProxy", "proxy:123");
    settings.setValue("fUseSeparateProxyTor", true);
    settings.setValue("addrSeparateProxyTor", "onion:234");

    settings.sync();

    OptionsModel options{m_node};
    bilingual_str error;
    QVERIFY(options.Init(error));

    // The source store keeps every key: the old wallet's configuration
    // survives the new wallet's first launch.
    QVERIFY(settings.contains("nDatabaseCache"));
    QVERIFY(settings.contains("nThreadsScriptVerif"));
    QVERIFY(settings.contains("fUseUPnP"));
    QVERIFY(settings.contains("fListen"));
    QVERIFY(settings.contains("bPrune"));
    QVERIFY(settings.contains("nPruneSize"));
    QVERIFY(settings.contains("fUseProxy"));
    QVERIFY(settings.contains("addrProxy"));
    QVERIFY(settings.contains("fUseSeparateProxyTor"));
    QVERIFY(settings.contains("addrSeparateProxyTor"));

    // A pre-migration backup of the whole store exists in the datadir and
    // holds the seeded values (existence alone can be satisfied by another
    // suite's leftover file -- check content).
    QSettings backup(GUIUtil::PathToQString(gArgs.GetDataDirNet() / "guisettings.migrate.bak"), QSettings::IniFormat);
    QCOMPARE(backup.value("nDatabaseCache").toInt(), 600);
    QCOMPARE(backup.value("addrProxy").toString(), QString("proxy:123"));

    // The values were imported, and the one-time gate is recorded.
    std::ifstream file(gArgs.GetDataDirNet() / "settings.json");
    QCOMPARE(std::string(std::istreambuf_iterator<char>(file), std::istreambuf_iterator<char>()).c_str(), "{\n"
        "    \"dbcache\": \"600\",\n"
        "    \"gui_migrated\": true,\n"
        "    \"listen\": false,\n"
        "    \"onion\": \"onion:234\",\n"
        "    \"par\": \"12\",\n"
        "    \"proxy\": \"proxy:123\",\n"
        "    \"prune\": \"2861\"\n"
        "}\n");

    // Second Init: the gate holds -- mutate a source value and verify it is
    // NOT re-imported over the stored setting.
    settings.setValue("nDatabaseCache", 999);
    settings.sync();
    OptionsModel options2{m_node};
    QVERIFY(options2.Init(error));
    QCOMPARE(options2.getOption(OptionsModel::DatabaseCache).toInt(), 600);

    // Clean up the retained keys so later test cases start from scratch.
    for (const QString& key : settings.allKeys()) settings.remove(key);
    settings.sync();
    fs::remove(gArgs.GetDataDirNet() / "guisettings.migrate.bak");
}

void OptionTests::integerGetArgBug()
{
    // Test regression https://github.com/bitcoin/bitcoin/issues/24457. Ensure
    // that setting integer prune value doesn't cause an exception to be thrown
    // in the OptionsModel constructor
    gArgs.LockSettings([&](common::Settings& settings) {
        settings.forced_settings.erase("prune");
        settings.rw_settings["prune"] = 3814;
    });
    gArgs.WriteSettingsFile();
    bilingual_str error;
    QVERIFY(OptionsModel{m_node}.Init(error));
    gArgs.LockSettings([&](common::Settings& settings) {
        settings.rw_settings.erase("prune");
    });
    gArgs.WriteSettingsFile();
}

void OptionTests::parametersInteraction()
{
    // Test that the bug https://github.com/bitcoin-core/gui/issues/567 does not resurface.
    // It was fixed via https://github.com/bitcoin-core/gui/pull/568.
    // With fListen=false in ~/.config/argentum/argentum-Qt.conf and all else left as default,
    // argentum-qt should set both -listen and -listenonion to false and start successfully.
    gArgs.LockSettings([&](common::Settings& s) {
        s.forced_settings.erase("listen");
        s.forced_settings.erase("listenonion");
    });
    QVERIFY(!gArgs.IsArgSet("-listen"));
    QVERIFY(!gArgs.IsArgSet("-listenonion"));

    QSettings settings;
    settings.setValue("fListen", false);

    bilingual_str error;
    QVERIFY(OptionsModel{m_node}.Init(error));

    const bool expected{false};

    QVERIFY(gArgs.IsArgSet("-listen"));
    QCOMPARE(gArgs.GetBoolArg("-listen", !expected), expected);

    QVERIFY(gArgs.IsArgSet("-listenonion"));
    QCOMPARE(gArgs.GetBoolArg("-listenonion", !expected), expected);

    QVERIFY(AppInitParameterInteraction(gArgs));

    // cleanup
    settings.remove("fListen");
    QVERIFY(!settings.contains("fListen"));
    gArgs.ClearPathCache();
}

void OptionTests::extractFilter()
{
    QString filter = QString("Partially Signed Transaction (Binary) (*.psbt)");
    QCOMPARE(GUIUtil::ExtractFirstSuffixFromFilter(filter), "psbt");

    filter = QString("Image (*.png *.jpg)");
    QCOMPARE(GUIUtil::ExtractFirstSuffixFromFilter(filter), "png");
}

void OptionTests::optionsDialogUniqueNames()
{
    // arg: the Options form must not use an object name twice. uic renames
    // the second copy by appending "1", and it resolves a label's buddy name
    // to either copy from one run to the next, so the GUI build is not
    // reproducible and a shortcut can focus a field that nothing reads.
    OptionsDialog dialog(nullptr, /*enableWallet=*/true);
    QSet<QString> names;
    for (const QObject* object : dialog.findChildren<QObject*>()) {
        names.insert(object->objectName());
    }
    for (const QString& name : names) {
        if (name.isEmpty()) continue;
        QVERIFY2(!names.contains(name + "1"), qPrintable(name + " and " + name + "1"));
    }
}

void OptionTests::optionsDialogBuddies()
{
    // arg: each label's shortcut must reach its own field. A label copied
    // from another row keeps that row's buddy unless it is changed: the
    // theme label once focused the language list.
    OptionsDialog dialog(nullptr, /*enableWallet=*/true);
    QSet<const QWidget*> buddies;
    for (const QLabel* label : dialog.findChildren<QLabel*>()) {
        if (!label->buddy()) continue;
        QVERIFY2(!buddies.contains(label->buddy()), qPrintable(label->objectName() + " shares its buddy " + label->buddy()->objectName()));
        buddies.insert(label->buddy());
    }
    const QLabel* signer_label = dialog.findChild<QLabel*>("externalSignerPathLabel");
    const QLineEdit* signer_path = dialog.findChild<QLineEdit*>("externalSignerPath");
    QVERIFY(signer_label && signer_path);
    QVERIFY2(signer_label->buddy() == signer_path, qPrintable(signer_label->buddy() ? signer_label->buddy()->objectName() : QString("no buddy")));
    const QLabel* theme_label = dialog.findChild<QLabel*>("themeLabel");
    const QWidget* theme = dialog.findChild<QWidget*>("theme");
    QVERIFY(theme_label && theme);
    QVERIFY2(theme_label->buddy() == theme, qPrintable(theme_label->buddy() ? theme_label->buddy()->objectName() : QString("no buddy")));
}
