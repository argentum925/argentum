// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#ifndef DIGIBYTE_QT_TEST_OPTIONTESTS_H
#define DIGIBYTE_QT_TEST_OPTIONTESTS_H

#include <common/settings.h>
#include <qt/optionsmodel.h>
#include <univalue.h>

#include <QObject>

class OptionTests : public QObject
{
    Q_OBJECT
public:
    explicit OptionTests(interfaces::Node& node);

private Q_SLOTS:
    void init(); // called before each test function execution.
    void migrateSettings();
    void integerGetArgBug();
    void parametersInteraction();
    void extractFilter();
    void optionsDialogUniqueNames();
    void optionsDialogBuddies();

private:
    interfaces::Node& m_node;
    common::Settings m_previous_settings;
};

#endif // DIGIBYTE_QT_TEST_OPTIONTESTS_H
