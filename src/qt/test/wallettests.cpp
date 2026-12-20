// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <qt/test/wallettests.h>
#include <qt/test/util.h>

#include <wallet/coincontrol.h>
#include <coins.h>
#include <consensus/consensus.h>
#include <interfaces/chain.h>
#include <interfaces/node.h>
#include <key_io.h>
#include <node/context.h>
#include <node/interface_ui.h>
#include <policy/policy.h>
#include <qt/digibyteamountfield.h>
#include <qt/digibyteunits.h>
#include <qt/clientmodel.h>
#include <qt/coincontroldialog.h>
#include <qt/optionsmodel.h>
#include <qt/overviewpage.h>
#include <qt/platformstyle.h>
#include <qt/qvalidatedlineedit.h>
#include <qt/receivecoinsdialog.h>
#include <qt/receiverequestdialog.h>
#include <qt/recentrequeststablemodel.h>
#include <qt/sendcoinsdialog.h>
#include <qt/sendcoinsentry.h>
#include <qt/transactionfilterproxy.h>
#include <qt/transactiontablemodel.h>
#include <qt/transactionview.h>
#include <qt/walletcontroller.h>
#include <qt/walletmodel.h>
#include <qt/walletview.h>
#include <script/sign.h>
#include <script/signingprovider.h>
#include <script/solver.h>
#include <test/util/setup_common.h>
#include <validation.h>
#include <wallet/test/util.h>
#include <wallet/wallet.h>
#include <wallet/walletutil.h>

#include <algorithm>
#include <chrono>
#include <functional>
#include <memory>
#include <set>

#include <QAbstractButton>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QEvent>
#include <QEventLoop>
#include <QFile>
#include <QFileDialog>
#include <QHeaderView>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QMessageBox>
#include <QObject>
#include <QPalette>
#include <QPointer>
#include <QPushButton>
#include <QRadioButton>
#include <QSettings>
#include <QSignalSpy>
#include <QStringList>
#include <QTemporaryDir>
#include <QTimer>
#include <QTreeWidget>
#include <QVBoxLayout>
#include <QTextEdit>
#include <QListView>
#include <QDialogButtonBox>

using wallet::AddWallet;
using wallet::CreateMockableWalletDatabase;
using wallet::RemoveWallet;
using wallet::WALLET_FLAG_DESCRIPTORS;
using wallet::WALLET_FLAG_DISABLE_PRIVATE_KEYS;
using wallet::WalletContext;
using wallet::WalletDescriptor;
using wallet::WalletRescanReserver;

namespace
{
//! Press "Yes" or "Cancel" buttons in modal send confirmation dialog.
void ConfirmSend(QString* text = nullptr, QMessageBox::StandardButton confirm_type = QMessageBox::Yes)
{
    QTimer::singleShot(0, [text, confirm_type]() {
        for (QWidget* widget : QApplication::topLevelWidgets()) {
            if (widget->inherits("SendConfirmationDialog")) {
                SendConfirmationDialog* dialog = qobject_cast<SendConfirmationDialog*>(widget);
                if (text) *text = dialog->text();
                QAbstractButton* button = dialog->button(confirm_type);
                button->setEnabled(true);
                button->click();
            }
        }
    });
}

//! Send coins to address and return txid.
uint256 SendCoins(wallet::CWallet& wallet, SendCoinsDialog& sendCoinsDialog, const CTxDestination& address, CAmount amount,
                  QMessageBox::StandardButton confirm_type = QMessageBox::Yes)
{
    QVBoxLayout* entries = sendCoinsDialog.findChild<QVBoxLayout*>("entries");
    SendCoinsEntry* entry = qobject_cast<SendCoinsEntry*>(entries->itemAt(0)->widget());
    entry->findChild<QValidatedLineEdit*>("payTo")->setText(QString::fromStdString(EncodeDestination(address)));
    entry->findChild<DigiByteAmountField*>("payAmount")->setValue(amount);
    uint256 txid;
    boost::signals2::scoped_connection c(wallet.NotifyTransactionChanged.connect([&txid](const uint256& hash, ChangeType status) {
        if (status == CT_NEW) txid = hash;
    }));
    ConfirmSend(/*text=*/nullptr, confirm_type);
    bool invoked = QMetaObject::invokeMethod(&sendCoinsDialog, "sendButtonClicked", Q_ARG(bool, false));
    assert(invoked);
    return txid;
}

//! Sum the outputs of a wallet transaction that pay to address.
CAmount AmountPaidTo(wallet::CWallet& wallet, const uint256& txid, const CTxDestination& address)
{
    const CScript script{GetScriptForDestination(address)};
    LOCK(wallet.cs_wallet);
    const wallet::CWalletTx* wtx{wallet.GetWalletTx(txid)};
    assert(wtx);
    CAmount paid{0};
    for (const CTxOut& out : wtx->tx->vout) {
        if (out.scriptPubKey == script) paid += out.nValue;
    }
    return paid;
}

//! Find index of txid in transaction list.
QModelIndex FindTx(const QAbstractItemModel& model, const uint256& txid)
{
    QString hash = QString::fromStdString(txid.ToString());
    int rows = model.rowCount({});
    for (int row = 0; row < rows; ++row) {
        QModelIndex index = model.index(row, 0, {});
        if (model.data(index, TransactionTableModel::TxHashRole) == hash) {
            return index;
        }
    }
    return {};
}

void CompareBalance(WalletModel& walletModel, CAmount expected_balance, QLabel* balance_label_to_check)
{
    DigiByteUnit unit = walletModel.getOptionsModel()->getDisplayUnit();
    QString balanceComparison = DigiByteUnits::formatWithUnit(unit, expected_balance, false, DigiByteUnits::SeparatorStyle::ALWAYS);
    QCOMPARE(balance_label_to_check->text().trimmed(), balanceComparison);
}

// Verify the 'useAvailableBalance' functionality. With and without manually selected coins.
// Case 1: No coin control selected coins.
// 'useAvailableBalance' should fill the amount edit box with the total available balance
// Case 2: With coin control selected coins.
// 'useAvailableBalance' should fill the amount edit box with the sum of the selected coins values.
void VerifyUseAvailableBalance(SendCoinsDialog& sendCoinsDialog, const WalletModel& walletModel)
{
    // Verify first entry amount and "useAvailableBalance" button
    QVBoxLayout* entries = sendCoinsDialog.findChild<QVBoxLayout*>("entries");
    QVERIFY(entries->count() == 1); // only one entry
    SendCoinsEntry* send_entry = qobject_cast<SendCoinsEntry*>(entries->itemAt(0)->widget());
    QVERIFY(send_entry->getValue().amount == 0);
    // Now click "useAvailableBalance", check updated balance (the entire wallet balance should be set)
    Q_EMIT send_entry->useAvailableBalance(send_entry);
    // The amount field is filled from the model's cached balance, so the
    // expected value must come from the wallet itself to be independent.
    QVERIFY(send_entry->getValue().amount == walletModel.wallet().getBalance());

    // Now manually select two coins and click on "useAvailableBalance". Then check updated balance
    // (only the sum of the selected coins should be set).
    int COINS_TO_SELECT = 2;
    auto coins = walletModel.wallet().listCoins();
    CAmount sum_selected_coins = 0;
    int selected = 0;
    QVERIFY(coins.size() == 1); // context check, coins received only on one destination
    for (const auto& [outpoint, tx_out] : coins.begin()->second) {
        sendCoinsDialog.getCoinControl()->Select(outpoint);
        sum_selected_coins += tx_out.txout.nValue;
        if (++selected == COINS_TO_SELECT) break;
    }
    QVERIFY(selected == COINS_TO_SELECT);

    // Now that we have 2 coins selected, "useAvailableBalance" should update the balance label only with
    // the sum of them.
    Q_EMIT send_entry->useAvailableBalance(send_entry);
    QVERIFY(send_entry->getValue().amount == sum_selected_coins);
}

void SyncUpWallet(const std::shared_ptr<wallet::CWallet>& wallet, interfaces::Node& node)
{
    WalletRescanReserver reserver(*wallet);
    reserver.reserve();
    wallet::CWallet::ScanResult result = wallet->ScanForWalletTransactions(Params().GetConsensus().hashGenesisBlock, /*start_height=*/0, /*max_height=*/{}, reserver, /*fUpdate=*/true, /*save_progress=*/false);
    QCOMPARE(result.status, wallet::CWallet::ScanResult::SUCCESS);
    QCOMPARE(result.last_scanned_block, WITH_LOCK(node.context()->chainman->GetMutex(), return node.context()->chainman->ActiveChain().Tip()->GetBlockHash()));
    QVERIFY(result.last_failed_block.IsNull());
}

std::shared_ptr<wallet::CWallet> SetupLegacyWatchOnlyWallet(interfaces::Node& node, TestChain100Setup& test)
{
    std::shared_ptr<wallet::CWallet> wallet = std::make_shared<wallet::CWallet>(node.context()->chain.get(), "", CreateMockableWalletDatabase());
    wallet->LoadWallet();
    {
        LOCK(wallet->cs_wallet);
        wallet->SetWalletFlag(WALLET_FLAG_DISABLE_PRIVATE_KEYS);
        wallet->SetupLegacyScriptPubKeyMan();
        // Add watched key
        CPubKey pubKey = test.coinbaseKey.GetPubKey();
        bool import_keys = wallet->ImportPubKeys({pubKey.GetID()}, {{pubKey.GetID(), pubKey}} , /*key_origins=*/{}, /*add_keypool=*/false, /*internal=*/false, /*timestamp=*/1);
        assert(import_keys);
        wallet->SetLastBlockProcessed(105, WITH_LOCK(node.context()->chainman->GetMutex(), return node.context()->chainman->ActiveChain().Tip()->GetBlockHash()));
    }
    SyncUpWallet(wallet, node);
    return wallet;
}

std::shared_ptr<wallet::CWallet> SetupDescriptorsWallet(interfaces::Node& node, TestChain100Setup& test)
{
    std::shared_ptr<wallet::CWallet> wallet = std::make_shared<wallet::CWallet>(node.context()->chain.get(), "", CreateMockableWalletDatabase());
    wallet->LoadWallet();
    LOCK(wallet->cs_wallet);
    wallet->SetWalletFlag(WALLET_FLAG_DESCRIPTORS);
    wallet->SetupDescriptorScriptPubKeyMans();

    // Add the coinbase key
    FlatSigningProvider provider;
    std::string error;
    std::unique_ptr<Descriptor> desc = Parse("combo(" + EncodeSecret(test.coinbaseKey) + ")", provider, error, /* require_checksum=*/ false);
    assert(desc);
    WalletDescriptor w_desc(std::move(desc), 0, 0, 1, 1);
    Assert(wallet->AddWalletDescriptor(w_desc, provider, "", false));
    CTxDestination dest = GetDestinationForKey(test.coinbaseKey.GetPubKey(), wallet->m_default_address_type);
    wallet->SetAddressBook(dest, "", wallet::AddressPurpose::RECEIVE);
    wallet->SetLastBlockProcessed(105, WITH_LOCK(node.context()->chainman->GetMutex(), return node.context()->chainman->ActiveChain().Tip()->GetBlockHash()));
    SyncUpWallet(wallet, node);
    wallet->SetBroadcastTransactions(true);
    return wallet;
}

struct MiniGUI {
public:
    SendCoinsDialog sendCoinsDialog;
    TransactionView transactionView;
    OptionsModel optionsModel;
    std::unique_ptr<ClientModel> clientModel;
    std::unique_ptr<WalletModel> walletModel;

    MiniGUI(interfaces::Node& node, const PlatformStyle* platformStyle) : sendCoinsDialog(platformStyle), transactionView(platformStyle), optionsModel(node) {
        bilingual_str error;
        QVERIFY(optionsModel.Init(error));
        clientModel = std::make_unique<ClientModel>(node, &optionsModel);
    }

    void initModelForWallet(interfaces::Node& node, const std::shared_ptr<wallet::CWallet>& wallet, const PlatformStyle* platformStyle)
    {
        WalletContext& context = *node.walletLoader().context();
        AddWallet(context, wallet);
        walletModel = std::make_unique<WalletModel>(interfaces::MakeWallet(context, wallet), *clientModel, platformStyle);
        RemoveWallet(context, wallet, /* load_on_start= */ std::nullopt);
        sendCoinsDialog.setModel(walletModel.get());
        transactionView.setModel(walletModel.get());
    }

};

//! Counts the events of one type received by widgets of one class (or a subclass) with one object name.
class EventCounter : public QObject
{
public:
    EventCounter(QEvent::Type type, const char* class_name, const QString& object_name)
        : m_type(type), m_class_name(class_name), m_object_name(object_name) {}

    int count{0};

protected:
    bool eventFilter(QObject* obj, QEvent* event) override
    {
        if (event->type() == m_type && obj->inherits(m_class_name) && obj->objectName() == m_object_name) ++count;
        return false;
    }

private:
    const QEvent::Type m_type;
    const char* const m_class_name;
    const QString m_object_name;
};

//! Creates a coin control dialog that restores tree mode from the saved setting.
std::unique_ptr<CoinControlDialog> CreateInTreeMode(wallet::CCoinControl& coin_control, WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    QSettings settings;
    settings.setValue("nCoinControlMode", false); // false = tree mode
    settings.remove("nCoinControlSortColumn");
    settings.remove("nCoinControlSortOrder");
    return std::make_unique<CoinControlDialog>(coin_control, &walletModel, platformStyle);
}

//! Shows a dialog as the GUI does.
void Show(QDialog& dialog)
{
    dialog.show();
    qApp->processEvents();
}

// arg: a coin control dialog restored to tree mode builds its coin list once on construction.
void TestCoinControlTreeModeBuild(WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    const auto coins = walletModel.wallet().listCoins();
    int num_coins = 0;
    for (const auto& group : coins) num_coins += int(group.second.size());
    QVERIFY(num_coins > int(coins.size())); // context check: an address row holds more than one coin

    // Each build disables the coin list, then enables it again.
    EventCounter builds(QEvent::EnabledChange, "QTreeWidget", "treeWidget");
    qApp->installEventFilter(&builds);
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    qApp->removeEventFilter(&builds);
    QCOMPARE(builds.count, 2);

    // The mode buttons still rebuild the list.
    Show(*dialog);
    QTreeWidget* tree = dialog->findChild<QTreeWidget*>("treeWidget");
    QCOMPARE(tree->topLevelItemCount(), int(coins.size()));
    dialog->findChild<QRadioButton*>("radioListMode")->click();
    QCOMPARE(tree->topLevelItemCount(), num_coins);
    dialog->findChild<QRadioButton*>("radioTreeMode")->click();
    QCOMPARE(tree->topLevelItemCount(), int(coins.size()));
}

// arg: ticking an address row in tree mode recounts the labels once, not once per coin.
void TestCoinControlTickAddressRow(WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    const auto coins = walletModel.wallet().listCoins();
    QVERIFY(coins.size() == 1); // context check, coins received only on one destination
    const auto& outputs = coins.begin()->second;
    QVERIFY(outputs.size() > 2);

    // A locked coin of the row is not selected.
    const COutPoint locked = std::get<0>(outputs.front());
    QVERIFY(walletModel.wallet().lockCoin(locked, /*write_to_db=*/false));
    struct UnlockOnExit {
        WalletModel& model;
        const COutPoint coin;
        ~UnlockOnExit() { model.wallet().unlockCoin(coin); }
    } unlock_on_exit{walletModel, locked}; // also after a failed check
    const int expected_quantity = int(outputs.size()) - 1;
    CAmount expected_amount = 0;
    for (const auto& [outpoint, out] : outputs) {
        if (outpoint != locked) expected_amount += out.txout.nValue;
    }

    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QTreeWidget* tree = dialog->findChild<QTreeWidget*>("treeWidget");
    QCOMPARE(tree->topLevelItemCount(), 1);
    QTreeWidgetItem* row = tree->topLevelItem(0);
    QCOMPARE(row->childCount(), int(outputs.size()));

    // Each recount sets this label's tooltip once.
    EventCounter recounts(QEvent::ToolTipChange, "QLabel", "labelCoinControlFee");
    dialog->findChild<QLabel*>("labelCoinControlFee")->installEventFilter(&recounts);
    QLabel* quantity = dialog->findChild<QLabel*>("labelCoinControlQuantity");
    QLabel* amount = dialog->findChild<QLabel*>("labelCoinControlAmount");
    const DigiByteUnit unit = walletModel.getOptionsModel()->getDisplayUnit();

    // Column 0 holds the check boxes. setCheckState is what a click on a box does.
    QTreeWidgetItem* coin = row->child(row->child(0)->isDisabled() ? 1 : 0);
    coin->setCheckState(0, Qt::Checked);
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString("1"));
    QCOMPARE(recounts.count, 1);
    coin->setCheckState(0, Qt::Unchecked);
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString("0"));

    recounts.count = 0;
    row->setCheckState(0, Qt::Checked);
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString::number(expected_quantity));
    QCOMPARE(amount->text(), DigiByteUnits::formatWithUnit(unit, expected_amount));
    QCOMPARE(int(coin_control.ListSelected().size()), expected_quantity);
    QVERIFY(!coin_control.IsSelected(locked));
    QCOMPARE(recounts.count, 1);

    recounts.count = 0;
    row->setCheckState(0, Qt::Unchecked);
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString("0"));
    QVERIFY(!coin_control.HasSelected());
    QCOMPARE(recounts.count, 1);

    // "(un)select all" recounts once by itself.
    QPushButton* select_all = dialog->findChild<QPushButton*>("pushButtonSelectAll");
    recounts.count = 0;
    select_all->click();
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString::number(expected_quantity));
    QCOMPARE(recounts.count, 1);
    select_all->click();
    qApp->processEvents();
    QCOMPARE(quantity->text(), QString("0"));
}

// arg: closing the dialog while a label recount is queued. The recount is queued on the dialog, so a dialog deleted at
// once takes it with it. Closed as the GUI closes it (OK, then a deferred delete), the recount runs first. Either way
// the tick's selection stays: the send page reads it after the dialog has gone.
void TestCoinControlCloseWithRecountQueued(WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    for (const bool gui_close : {false, true}) {
        wallet::CCoinControl coin_control;
        auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
        Show(*dialog);
        QTreeWidgetItem* row = dialog->findChild<QTreeWidget*>("treeWidget")->topLevelItem(0);
        QVERIFY(row && row->childCount() > 0); // arg: tree mode: the address row holds its coins
        QTreeWidgetItem* coin = row->child(0);
        coin->setCheckState(0, Qt::Checked); // queues one recount on the dialog
        const QPointer<CoinControlDialog> dialog_alive{dialog.get()};
        if (gui_close) {
            dialog->setAttribute(Qt::WA_DeleteOnClose); // as GUIUtil::ShowModalDialogAsynchronously sets it
            dialog.release()->findChild<QDialogButtonBox*>("buttonBox")->button(QDialogButtonBox::Ok)->click();
            qApp->processEvents(); // runs the queued recount. With no event loop running, the deferred delete waits.
            QCoreApplication::sendPostedEvents(nullptr, QEvent::DeferredDelete);
        } else {
            dialog.reset();
            qApp->processEvents(); // a recount still queued for the deleted dialog would run here
        }
        QVERIFY(dialog_alive.isNull());
        QCOMPARE(coin_control.ListSelected().size(), size_t{1});
    }
}

//! arg: the Backup Wallet action does not offer to replace an existing file, and leaves one as it is.
//! The fixture wallet's database is a mock, so the last case checks the action's message and not a file.
void TestBackupWalletKeepsExistingFile(WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    WalletView wallet_view(&walletModel, platformStyle, nullptr);
    QStringList messages;
    QObject::connect(&wallet_view, &WalletView::message, [&messages](const QString&, const QString& text, unsigned int) { messages << text; });

    // arg: this test drives Qt's own file dialog, through its name field. A display plugin with native dialogs (the
    // Windows one, for example) would show the system's dialog, which has no such field, so ask for Qt's own here and
    // put the setting back afterwards.
    const bool native_allowed{!QCoreApplication::testAttribute(Qt::AA_DontUseNativeDialogs)};
    QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs);
    struct RestoreNativeDialogs {
        bool allowed;
        ~RestoreNativeDialogs() { QCoreApplication::setAttribute(Qt::AA_DontUseNativeDialogs, !allowed); }
    } restore_native_dialogs{native_allowed};

    // Gives `path` to the save dialog and accepts it. If a box then asks a question, notes that and answers yes.
    // The timers belong to `timers`, so that none is left to fire after this function returns.
    bool asked{false};
    QObject timers;
    auto choose = [&asked, &timers](const QString& path) {
        QTimer::singleShot(500, &timers, [path, &asked, &timers] {
            for (QWidget* widget : QApplication::topLevelWidgets()) {
                if (auto* dialog = qobject_cast<QFileDialog*>(widget)) {
                    QTimer::singleShot(500, &timers, [&asked] {
                        for (QWidget* top : QApplication::topLevelWidgets()) {
                            if (auto* box = qobject_cast<QMessageBox*>(top)) {
                                asked = true;
                                box->button(QMessageBox::Yes)->click();
                            }
                        }
                    });
                    // selectFile() leaves the name field alone while that field has the focus, so set it directly.
                    QLineEdit* name_field = dialog->findChild<QLineEdit*>("fileNameEdit");
                    if (!name_field) {
                        // arg: only Qt's own dialog has it. Close any other dialog, so the test fails here and does
                        // not wait on it.
                        QMetaObject::invokeMethod(dialog, "reject");
                        QFAIL("the file dialog has no fileNameEdit field");
                    }
                    name_field->setText(path);
                    QMetaObject::invokeMethod(dialog, "accept");
                }
            }
        });
    };
    const QByteArray content{"not a wallet"};
    auto read = [](const QString& path) {
        QFile file(path);
        return file.open(QIODevice::ReadOnly) ? file.readAll() : QByteArray{};
    };

    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const QString existing = dir.filePath("existing.dat");
    {
        QFile file(existing);
        QVERIFY(file.open(QIODevice::WriteOnly));
        QCOMPARE(file.write(content), qint64{content.size()});
    }

    // An existing file: no question, a message that names the reason, the file untouched.
    choose(existing);
    wallet_view.backupWallet();
    QVERIFY(!asked);
    QCOMPARE(messages.size(), 1);
    QVERIFY2(messages[0].contains("already exists"), qPrintable(messages[0]));
    QCOMPARE(read(existing), content);

    // The same file named without its suffix: the dialog adds .dat, and that name is the one checked.
    messages.clear();
    choose(dir.filePath("existing"));
    wallet_view.backupWallet();
    QVERIFY(!asked);
    QCOMPARE(messages.size(), 1);
    QVERIFY2(messages[0].contains("already exists"), qPrintable(messages[0]));
    QCOMPARE(read(existing), content);

    // A new name: the backup goes ahead.
    messages.clear();
    choose(dir.filePath("fresh.dat"));
    wallet_view.backupWallet();
    QVERIFY(!asked);
    QCOMPARE(messages.size(), 1);
    QVERIFY2(messages[0].contains("successfully saved"), qPrintable(messages[0]));
}

#ifdef USE_BDB
// arg: the GUI's restore of a damaged legacy backup, from where the Restore Wallet menu action hands over after its
// two dialogs. The restore runs on the controller's worker thread and fails after Berkeley DB has opened its
// environment in the new wallet folder; the GUI must report the failure in a message box, and that folder must go.
void TestRestoreDamagedBackup(interfaces::Node& node, ClientModel& client_model, const PlatformStyle* platform_style)
{
    QTemporaryDir dir;
    QVERIFY(dir.isValid());
    const fs::path backup{fs::PathFromString(dir.filePath("legacy.bak").toStdString())};
    {
        std::vector<bilingual_str> warnings;
        auto created{node.walletLoader().createWallet("gui_restore_source", /*passphrase=*/{}, /*wallet_creation_flags=*/0, warnings)};
        QVERIFY(created);
        QVERIFY((*created)->backupWallet(fs::PathToString(backup)));
        (*created)->remove();
    }
    // Keep the first page, so the file is still recognised as Berkeley DB, and overwrite the rest.
    QFile file(QString::fromStdString(fs::PathToString(backup)));
    QVERIFY(file.open(QIODevice::ReadWrite));
    QByteArray data{file.readAll()};
    QVERIFY(data.size() > 4096);
    QCOMPARE(data.mid(12, 4), QByteArray::fromHex("62310500")); // Berkeley DB btree magic
    data.replace(4096, data.size() - 4096, QByteArray(data.size() - 4096, '\xff'));
    QVERIFY(file.seek(0));
    QCOMPARE(file.write(data), qint64{data.size()});
    file.close();

    const std::string wallet_name{"gui_restore_damaged"};
    const fs::path wallet_dir{wallet::GetWalletDir() / fs::u8path(wallet_name)};
    QVERIFY(!fs::exists(wallet_dir));

    WalletController controller(client_model, platform_style, nullptr);
    auto* activity = new RestoreWalletActivity(&controller, nullptr);
    bool restored{false};
    bool finished{false};
    QString box_title;
    QString box_text;
    QObject::connect(activity, &RestoreWalletActivity::restored, [&restored] { restored = true; });
    QEventLoop loop;
    QObject::connect(activity, &WalletControllerActivity::finished, &loop, [&] { finished = true; loop.quit(); });
    // Reads and closes the message box the activity shows when it is done.
    QTimer poll;
    QObject::connect(&poll, &QTimer::timeout, [&] {
        for (QWidget* widget : QApplication::topLevelWidgets()) {
            if (auto* box = qobject_cast<QMessageBox*>(widget); box && box->isVisible()) {
                box_title = box->windowTitle();
                box_text = box->text();
                box->button(QMessageBox::Ok)->click();
            }
        }
    });
    poll.start(100);
    QTimer::singleShot(60000, &loop, &QEventLoop::quit);
    activity->restore(backup, wallet_name);
    loop.exec();
    poll.stop();

    QVERIFY(finished);
    QVERIFY(!restored);
    QCOMPARE(box_title, QString("Restore wallet failed"));
    QVERIFY2(box_text.contains("corrupt"), qPrintable(box_text));
    QVERIFY(!fs::exists(wallet_dir));
}
#endif

//! Simple qt wallet tests.
//
// Test widgets can be debugged interactively calling show() on them and
// manually running the event loop, e.g.:
//
//     sendCoinsDialog.show();
//     QEventLoop().exec();
//
// This also requires overriding the default minimal Qt platform:
//
//     QT_QPA_PLATFORM=xcb     src/qt/test/test_argentum-qt  # Linux
//     QT_QPA_PLATFORM=windows src/qt/test/test_argentum-qt  # Windows
//     QT_QPA_PLATFORM=cocoa   src/qt/test/test_argentum-qt  # macOS
void TestGUI(interfaces::Node& node, const std::shared_ptr<wallet::CWallet>& wallet)
{
    // Create widgets for sending coins and listing transactions.
    std::unique_ptr<const PlatformStyle> platformStyle(PlatformStyle::instantiate("other"));
    MiniGUI mini_gui(node, platformStyle.get());
    mini_gui.initModelForWallet(node, wallet, platformStyle.get());
    WalletModel& walletModel = *mini_gui.walletModel;
    SendCoinsDialog& sendCoinsDialog = mini_gui.sendCoinsDialog;
    TransactionView& transactionView = mini_gui.transactionView;

    // Update walletModel cached balance which will trigger an update for the 'labelBalance' QLabel.
    walletModel.pollBalanceChanged();
    // Check balance in send dialog
    CompareBalance(walletModel, walletModel.wallet().getBalance(), sendCoinsDialog.findChild<QLabel*>("labelBalance"));

    // Check 'UseAvailableBalance' functionality
    VerifyUseAvailableBalance(sendCoinsDialog, walletModel);

    {
        // Check balance in send dialog
        QLabel* balanceLabel = sendCoinsDialog.findChild<QLabel*>("labelBalance");
        QString balanceText = balanceLabel->text();
        DigiByteUnits::Unit unit = walletModel.getOptionsModel()->getDisplayUnit();
        CAmount balance = walletModel.wallet().getBalance();
        QString balanceComparison = DigiByteUnits::formatWithUnit(unit, balance, false, DigiByteUnits::SeparatorStyle::ALWAYS);
        QCOMPARE(balanceText, balanceComparison);
    }

    // Send two transactions, and verify they are added to transaction list.
    TransactionTableModel* transactionTableModel = walletModel.getTransactionTableModel();
    QCOMPARE(transactionTableModel->rowCount({}), 105);
    // VerifyUseAvailableBalance left "Subtract fee from amount" ticked; the first send clears the form.
    QVERIFY(sendCoinsDialog.findChild<QCheckBox*>("checkboxSubtractFeeFromAmount")->isChecked());
    uint256 txid1 = SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 5 * COIN);
    uint256 txid2 = SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 10 * COIN);
    // Transaction table model updates on a QueuedConnection, so process events to ensure it's updated.
    qApp->processEvents();
    QCOMPARE(transactionTableModel->rowCount({}), 107);
    QVERIFY(FindTx(*transactionTableModel, txid1).isValid());
    QVERIFY(FindTx(*transactionTableModel, txid2).isValid());

    // Verify the dialog paid the address what was entered. The fee came out of the first send only.
    const CAmount paid1{AmountPaidTo(*wallet, txid1, PKHash())};
    QVERIFY(paid1 < 5 * COIN);
    QVERIFY(paid1 > 4 * COIN);
    QCOMPARE(AmountPaidTo(*wallet, txid2, PKHash()), CAmount{10 * COIN});

    // Check current balance on OverviewPage
    OverviewPage overviewPage(platformStyle.get());
    overviewPage.setWalletModel(&walletModel);
    walletModel.pollBalanceChanged(); // Manual balance polling update
    CompareBalance(walletModel, walletModel.wallet().getBalance(), overviewPage.findChild<QLabel*>("labelBalance"));

    // arg: the overview lists only the newest transactions, through a model of its own (RecentRowsModel in
    // overviewpage.cpp). Its rows are the first rows of the list sorted by date, newest first.
    QListView* recent_list = overviewPage.findChild<QListView*>("listTransactions");
    QVERIFY(recent_list);
    QAbstractItemModel* recent = recent_list->model();
    QVERIFY(recent);
    const auto tx_hash = [](const QModelIndex& index) { return index.data(TransactionTableModel::TxHashRole).toString(); };
    {
        TransactionFilterProxy sorted;
        sorted.setSourceModel(transactionTableModel);
        sorted.setSortRole(Qt::EditRole);
        sorted.setShowInactive(false);
        sorted.sort(TransactionTableModel::Date, Qt::DescendingOrder);
        QCOMPARE(sorted.rowCount(), 107);
        QCOMPARE(recent->rowCount(), 5);
        for (int row = 0; row < 5; ++row) {
            QCOMPARE(tx_hash(recent->index(row, TransactionTableModel::ToAddress)), tx_hash(sorted.index(row, TransactionTableModel::ToAddress)));
        }
        // A click on a row reports that row's transaction, as an index of the wallet's transaction table.
        QSignalSpy clicked(&overviewPage, &OverviewPage::transactionClicked);
        Q_EMIT recent_list->clicked(recent->index(2, TransactionTableModel::ToAddress));
        QCOMPARE(clicked.count(), 1);
        const QModelIndex opened{clicked.at(0).at(0).toModelIndex()};
        QVERIFY(opened.model() == transactionTableModel);
        QCOMPARE(tx_hash(opened), tx_hash(sorted.index(2, TransactionTableModel::ToAddress)));
    }
    // A new transaction enters the list, which keeps five rows and tells its view that its rows changed.
    QSignalSpy recent_reset(recent, &QAbstractItemModel::modelReset);
    const uint256 txid3{SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 1 * COIN)};
    qApp->processEvents();
    QCOMPARE(transactionTableModel->rowCount({}), 108);
    QCOMPARE(recent->rowCount(), 5);
    QVERIFY(recent_reset.count() >= 1);
    {
        QStringList shown;
        for (int row = 0; row < 5; ++row) shown << tx_hash(recent->index(row, TransactionTableModel::ToAddress));
        QVERIFY(shown.contains(QString::fromStdString(txid3.ToString())));
        QVERIFY(shown.contains(QString::fromStdString(txid2.ToString())));
        QVERIFY(shown.contains(QString::fromStdString(txid1.ToString())));
    }

    // A shown transaction leaves the table: the next one takes its place. The table removes a row on this status without
    // asking the wallet, which still has the transaction, so it can be put back.
    {
        const auto shown_sorted = [&](const QAbstractItemModel& model) {
            QStringList hashes;
            for (int row = 0; row < 5; ++row) hashes << tx_hash(model.index(row, TransactionTableModel::ToAddress));
            hashes.sort();
            return hashes;
        };
        const QStringList before{shown_sorted(*recent)};
        const QString txid3_text{QString::fromStdString(txid3.ToString())};
        recent_reset.clear();
        transactionTableModel->updateTransaction(txid3_text, CT_DELETED, /*showTransaction=*/true);
        QCOMPARE(transactionTableModel->rowCount({}), 107);
        QVERIFY(recent_reset.count() >= 1);
        QCOMPARE(recent->rowCount(), 5);
        TransactionFilterProxy sorted;
        sorted.setSourceModel(transactionTableModel);
        sorted.setSortRole(Qt::EditRole);
        sorted.setShowInactive(false);
        sorted.sort(TransactionTableModel::Date, Qt::DescendingOrder);
        QVERIFY(!shown_sorted(*recent).contains(txid3_text));
        QCOMPARE(shown_sorted(*recent), shown_sorted(sorted));
        transactionTableModel->updateTransaction(txid3_text, CT_NEW, /*showTransaction=*/true);
        QCOMPARE(transactionTableModel->rowCount({}), 108);
        QCOMPARE(shown_sorted(*recent), before);
    }

    // arg: after initial sync the client model sends at most one block notice per MODEL_UPDATE_DELAY, and the notice
    // for the newest block always arrives (ClientModel::TipChanged, SendPendingBlockTip).
    {
        std::vector<const CBlockIndex*> tips;
        {
            LOCK(cs_main);
            const CChain& chain{Assert(node.context())->chainman->ActiveChain()};
            QVERIFY(chain.Height() >= 20);
            for (int height = chain.Height() - 19; height <= chain.Height(); ++height) tips.push_back(chain[height]);
        }
        QSignalSpy block_notices(mini_gui.clientModel.get(), &ClientModel::numBlocksChanged);
        for (const CBlockIndex* tip : tips) {
            uiInterface.NotifyBlockTip(SynchronizationState::POST_INIT, tip);
        }
        QTRY_VERIFY(block_notices.count() >= 1 && block_notices.last().at(0).toInt() == tips.back()->nHeight);
        QVERIFY(block_notices.count() < static_cast<int>(tips.size()));
    }

    // arg: a change of the shown rows' data (their confirmations) reaches the overview's list.
    {
        QSignalSpy recent_changed(recent, &QAbstractItemModel::dataChanged);
        transactionTableModel->updateConfirmations();
        qApp->processEvents();
        QVERIFY(recent_changed.count() >= 1);
    }

    // arg: TransactionFilterProxy::filterAcceptsRow() makes each lookup (date, search text, amount) only when its
    // filter is set. An unset filter passes every row, and a set filter still rejects the rows it rejected before.
    {
        TransactionFilterProxy filtered;
        filtered.setSourceModel(transactionTableModel);
        const int all_rows{transactionTableModel->rowCount({})};
        QVERIFY(all_rows > 100);
        QCOMPARE(filtered.rowCount(), all_rows);

        const QString txid1_text{QString::fromStdString(txid1.ToString())};
        filtered.setSearchString(txid1_text);
        QVERIFY(filtered.rowCount() >= 1);
        QVERIFY(filtered.rowCount() < all_rows);
        for (int row = 0; row < filtered.rowCount(); ++row) QCOMPARE(tx_hash(filtered.index(row, TransactionTableModel::ToAddress)), txid1_text);
        filtered.setSearchString("no transaction has this text");
        QCOMPARE(filtered.rowCount(), 0);
        filtered.setSearchString("");
        QCOMPARE(filtered.rowCount(), all_rows);

        // The expected count comes from the table itself, not from the filter.
        const CAmount min_amount{3 * COIN};
        int rows_at_least{0};
        for (int row = 0; row < all_rows; ++row) {
            if (llabs(transactionTableModel->index(row, TransactionTableModel::Amount).data(TransactionTableModel::AmountRole).toLongLong()) >= min_amount) ++rows_at_least;
        }
        QVERIFY(rows_at_least > 0);
        QVERIFY(rows_at_least < all_rows);
        filtered.setMinAmount(min_amount);
        QCOMPARE(filtered.rowCount(), rows_at_least);
        filtered.setMinAmount(0);
        QCOMPARE(filtered.rowCount(), all_rows);

        filtered.setDateRange(QDateTime::currentDateTime().addYears(50), std::nullopt);
        QCOMPARE(filtered.rowCount(), 0);
        filtered.setDateRange(std::nullopt, QDateTime::fromSecsSinceEpoch(1));
        QCOMPARE(filtered.rowCount(), 0);
        filtered.setDateRange(std::nullopt, std::nullopt);
        QCOMPARE(filtered.rowCount(), all_rows);
    }

    // arg: the wallet interface's tryGetTxStatus() keeps the time of the wallet's last block and looks it up again
    // when the last block changes. The last block is set by hand here (the test wallet gets no block notices); the
    // lookup itself is the real code.
    {
        const CBlockIndex* tip_block;
        const CBlockIndex* older_block;
        {
            LOCK(cs_main);
            const CChain& chain{Assert(node.context())->chainman->ActiveChain()};
            tip_block = chain.Tip();
            older_block = chain[50];
        }
        QVERIFY(tip_block->GetBlockTime() != older_block->GetBlockTime());
        interfaces::WalletTxStatus tx_status;
        int num_blocks{-1};
        int64_t block_time{-1};
        QVERIFY(walletModel.wallet().tryGetTxStatus(txid1, tx_status, num_blocks, block_time));
        QCOMPARE(num_blocks, tip_block->nHeight);
        QCOMPARE(block_time, tip_block->GetBlockTime());
        WITH_LOCK(wallet->cs_wallet, wallet->SetLastBlockProcessed(older_block->nHeight, older_block->GetBlockHash()));
        QVERIFY(walletModel.wallet().tryGetTxStatus(txid1, tx_status, num_blocks, block_time));
        QCOMPARE(num_blocks, older_block->nHeight);
        QCOMPARE(block_time, older_block->GetBlockTime());
        WITH_LOCK(wallet->cs_wallet, wallet->SetLastBlockProcessed(tip_block->nHeight, tip_block->GetBlockHash()));
        QVERIFY(walletModel.wallet().tryGetTxStatus(txid1, tx_status, num_blocks, block_time));
        QCOMPARE(block_time, tip_block->GetBlockTime());
    }

    // Check Request Payment button
    ReceiveCoinsDialog receiveCoinsDialog(platformStyle.get());
    receiveCoinsDialog.setModel(&walletModel);
    RecentRequestsTableModel* requestTableModel = walletModel.getRecentRequestsTableModel();

    // Label input
    QLineEdit* labelInput = receiveCoinsDialog.findChild<QLineEdit*>("reqLabel");
    labelInput->setText("TEST_LABEL_1");

    // Amount input
    DigiByteAmountField* amountInput = receiveCoinsDialog.findChild<DigiByteAmountField*>("reqAmount");
    amountInput->setValue(1);

    // Message input
    QLineEdit* messageInput = receiveCoinsDialog.findChild<QLineEdit*>("reqMessage");
    messageInput->setText("TEST_MESSAGE_1");
    int initialRowCount = requestTableModel->rowCount({});
    QPushButton* requestPaymentButton = receiveCoinsDialog.findChild<QPushButton*>("receiveButton");
    requestPaymentButton->click();
    QString address;
    for (QWidget* widget : QApplication::topLevelWidgets()) {
        if (widget->inherits("ReceiveRequestDialog")) {
            ReceiveRequestDialog* receiveRequestDialog = qobject_cast<ReceiveRequestDialog*>(widget);
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("payment_header")->text(), QString("Payment information"));
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("uri_tag")->text(), QString("URI:"));
            QString uri = receiveRequestDialog->QObject::findChild<QLabel*>("uri_content")->text();
            QCOMPARE(uri.count("argentum:"), 2);
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("address_tag")->text(), QString("Address:"));
            QVERIFY(address.isEmpty());
            address = receiveRequestDialog->QObject::findChild<QLabel*>("address_content")->text();
            QVERIFY(!address.isEmpty());

            QCOMPARE(uri.count("amount=0.00000001"), 2);
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("amount_tag")->text(), QString("Amount:"));
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("amount_content")->text(), QString::fromStdString("0.00000001 " + CURRENCY_UNIT));

            QCOMPARE(uri.count("label=TEST_LABEL_1"), 2);
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("label_tag")->text(), QString("Label:"));
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("label_content")->text(), QString("TEST_LABEL_1"));

            QCOMPARE(uri.count("message=TEST_MESSAGE_1"), 2);
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("message_tag")->text(), QString("Message:"));
            QCOMPARE(receiveRequestDialog->QObject::findChild<QLabel*>("message_content")->text(), QString("TEST_MESSAGE_1"));
        }
    }

    // Clear button
    QPushButton* clearButton = receiveCoinsDialog.findChild<QPushButton*>("clearButton");
    clearButton->click();
    QCOMPARE(labelInput->text(), QString(""));
    QCOMPARE(amountInput->value(), CAmount(0));
    QCOMPARE(messageInput->text(), QString(""));

    // Check addition to history
    int currentRowCount = requestTableModel->rowCount({});
    QCOMPARE(currentRowCount, initialRowCount+1);

    // Check addition to wallet
    std::vector<std::string> requests = walletModel.wallet().getAddressReceiveRequests();
    QCOMPARE(requests.size(), size_t{1});
    RecentRequestEntry entry;
    DataStream{MakeUCharSpan(requests[0])} >> entry;
    QCOMPARE(entry.nVersion, int{1});
    QCOMPARE(entry.id, int64_t{1});
    QVERIFY(entry.date.isValid());
    QCOMPARE(entry.recipient.address, address);
    QCOMPARE(entry.recipient.label, QString{"TEST_LABEL_1"});
    QCOMPARE(entry.recipient.amount, CAmount{1});
    QCOMPARE(entry.recipient.message, QString{"TEST_MESSAGE_1"});
    QCOMPARE(entry.recipient.sPaymentRequest, std::string{});
    QCOMPARE(entry.recipient.authenticatedMerchant, QString{});

    // Check Remove button
    QTableView* table = receiveCoinsDialog.findChild<QTableView*>("recentRequestsView");
    table->selectRow(currentRowCount-1);
    QPushButton* removeRequestButton = receiveCoinsDialog.findChild<QPushButton*>("removeRequestButton");
    removeRequestButton->click();
    QCOMPARE(requestTableModel->rowCount({}), currentRowCount-1);

    // Check removal from wallet
    QCOMPARE(walletModel.wallet().getAddressReceiveRequests().size(), size_t{0});

    TestBackupWalletKeepsExistingFile(walletModel, platformStyle.get());
#ifdef USE_BDB
    TestRestoreDamagedBackup(node, *mini_gui.clientModel, platformStyle.get());
#endif
}

// arg: the overview's list of recent transactions with a wallet that has no transactions
void TestOverviewEmptyWallet(interfaces::Node& node)
{
    std::shared_ptr<wallet::CWallet> wallet = std::make_shared<wallet::CWallet>(node.context()->chain.get(), "", CreateMockableWalletDatabase());
    wallet->LoadWallet();
    {
        LOCK(wallet->cs_wallet);
        wallet->SetWalletFlag(WALLET_FLAG_DESCRIPTORS);
        wallet->SetupDescriptorScriptPubKeyMans();
        wallet->SetLastBlockProcessed(105, WITH_LOCK(node.context()->chainman->GetMutex(), return node.context()->chainman->ActiveChain().Tip()->GetBlockHash()));
    }
    std::unique_ptr<const PlatformStyle> platformStyle(PlatformStyle::instantiate("other"));
    MiniGUI mini_gui(node, platformStyle.get());
    mini_gui.initModelForWallet(node, wallet, platformStyle.get());
    OverviewPage overview_page(platformStyle.get());
    overview_page.setWalletModel(mini_gui.walletModel.get());
    QCOMPARE(mini_gui.walletModel->getTransactionTableModel()->rowCount({}), 0);
    QAbstractItemModel* recent = overview_page.findChild<QListView*>("listTransactions")->model();
    QCOMPARE(recent->rowCount(), 0);
    QVERIFY(!recent->index(0, 0).isValid());
    mini_gui.walletModel->pollBalanceChanged();
    qApp->processEvents();
    QCOMPARE(recent->rowCount(), 0);
}

void TestGUIWatchOnly(interfaces::Node& node, TestChain100Setup& test)
{
    const std::shared_ptr<wallet::CWallet>& wallet = SetupLegacyWatchOnlyWallet(node, test);

    // Create widgets and init models
    std::unique_ptr<const PlatformStyle> platformStyle(PlatformStyle::instantiate("other"));
    MiniGUI mini_gui(node, platformStyle.get());
    mini_gui.initModelForWallet(node, wallet, platformStyle.get());
    WalletModel& walletModel = *mini_gui.walletModel;
    SendCoinsDialog& sendCoinsDialog = mini_gui.sendCoinsDialog;

    // arg: the overview's list holds as many rows as the wallet has transactions, up to five
    {
        OverviewPage overview_page(platformStyle.get());
        overview_page.setWalletModel(&walletModel);
        const int rows{walletModel.getTransactionTableModel()->rowCount({})};
        QVERIFY(rows > 0);
        QCOMPARE(overview_page.findChild<QListView*>("listTransactions")->model()->rowCount(), std::min(rows, 5));
    }

    // Update walletModel cached balance which will trigger an update for the 'labelBalance' QLabel.
    walletModel.pollBalanceChanged();
    // Check balance in send dialog
    CompareBalance(walletModel, walletModel.wallet().getBalances().watch_only_balance,
                   sendCoinsDialog.findChild<QLabel*>("labelBalance"));

    // Set change address
    sendCoinsDialog.getCoinControl()->destChange = GetDestinationForKey(test.coinbaseKey.GetPubKey(), OutputType::LEGACY);

    // Time to reject "save" PSBT dialog ('SendCoins' locks the main thread until the dialog receives the event).
    QTimer timer;
    timer.setInterval(500);
    QObject::connect(&timer, &QTimer::timeout, [&](){
        for (QWidget* widget : QApplication::topLevelWidgets()) {
            if (widget->inherits("QMessageBox")) {
                QMessageBox* dialog = qobject_cast<QMessageBox*>(widget);
                QAbstractButton* button = dialog->button(QMessageBox::Discard);
                button->setEnabled(true);
                button->click();
                timer.stop();
                break;
            }
        }
    });
    timer.start(500);

    // Send tx and verify PSBT copied to the clipboard.
    SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 5 * COIN, QMessageBox::Save);
    const std::string& psbt_string = QApplication::clipboard()->text().toStdString();
    QVERIFY(!psbt_string.empty());

    // Decode psbt
    std::optional<std::vector<unsigned char>> decoded_psbt = DecodeBase64(psbt_string);
    QVERIFY(decoded_psbt);
    PartiallySignedTransaction psbt;
    std::string err;
    QVERIFY(DecodeRawPSBT(psbt, MakeByteSpan(*decoded_psbt), err));
}

// arg: a coin control dialog does not rebuild its coin list when it first appears. A style sheet that sets a dialog's
// colors changes its palette at that moment. A palette change while the dialog is shown still rebuilds the list.
void TestCoinControlFirstShowDoesNotRebuild(WalletModel& walletModel, const PlatformStyle* platformStyle)
{
    struct RestoreStyleSheet {
        const QString style_sheet{qApp->styleSheet()};
        ~RestoreStyleSheet() { qApp->setStyleSheet(style_sheet); }
    } restore_style_sheet;
    qApp->setStyleSheet("QDialog { background-color: #ffffff; color: #1a1a1a; }"); // the light theme's dialog rule

    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    EventCounter builds(QEvent::EnabledChange, "QTreeWidget", "treeWidget");
    EventCounter palette_changes(QEvent::PaletteChange, "QDialog", dialog->objectName());
    dialog->installEventFilter(&palette_changes);
    qApp->installEventFilter(&builds);
    Show(*dialog);
    qApp->removeEventFilter(&builds);
    QVERIFY(palette_changes.count > 0); // control: the style sheet did change the palette as the dialog appeared
    QCOMPARE(builds.count, 0);
    QCOMPARE(dialog->findChild<QTreeWidget*>("treeWidget")->topLevelItemCount(), int(walletModel.wallet().listCoins().size()));

    // A palette change while the dialog is shown rebuilds the list.
    builds.count = 0;
    qApp->installEventFilter(&builds);
    dialog->setPalette(QPalette(Qt::darkGray));
    qApp->removeEventFilter(&builds);
    QCOMPARE(builds.count, 2);
}

// arg: the coin control dialog in tree mode, on a wallet that holds the chain's mature coinbase outputs.
void TestCoinControl(interfaces::Node& node, TestChain100Setup& test)
{
    const std::shared_ptr<wallet::CWallet>& wallet = SetupDescriptorsWallet(node, test);
    std::unique_ptr<const PlatformStyle> platformStyle(PlatformStyle::instantiate("other"));
    MiniGUI mini_gui(node, platformStyle.get());
    mini_gui.initModelForWallet(node, wallet, platformStyle.get());
    TestCoinControlTreeModeBuild(*mini_gui.walletModel, platformStyle.get());
    TestCoinControlTickAddressRow(*mini_gui.walletModel, platformStyle.get());
    TestCoinControlCloseWithRecountQueued(*mini_gui.walletModel, platformStyle.get());
    TestCoinControlFirstShowDoesNotRebuild(*mini_gui.walletModel, platformStyle.get());
}

void TestGUI(interfaces::Node& node)
{
    // Set up wallet and chain with 105 blocks (5 mature blocks for spending).
    TestChain100Setup test;
    for (int i = 0; i < 5; ++i) {
        test.CreateAndProcessBlock({}, GetScriptForRawPubKey(test.coinbaseKey.GetPubKey()));
    }
    auto wallet_loader = interfaces::MakeWalletLoader(*test.m_node.chain, *Assert(test.m_node.args));
    test.m_node.wallet_loader = wallet_loader.get();
    node.setContext(&test.m_node);

    // "Full" GUI tests, use descriptor wallet
    const std::shared_ptr<wallet::CWallet>& desc_wallet = SetupDescriptorsWallet(node, test);
    TestGUI(node, desc_wallet);

    // Legacy watch-only wallet test
    // Verify PSBT creation.
    TestGUIWatchOnly(node, test);

    TestOverviewEmptyWallet(node);

    TestCoinControl(node, test);
}


// arg: the coin control auto-selector. Its fixture wallet has four address rows: A, 700 P2PKH coins; B, 20 P2PKH
// coins; C, 3 P2WPKH coins; D, 1,480 P2WPKH coins. Rows A and B take updateLabels' getPubKey branch, rows C and D its
// witness branch.
struct AutoSelectFixture {
    CKey key_a, key_b, key_c, key_d;
    std::vector<COutPoint> row_a, row_b, row_c, row_d; // in the funding transaction's output order
    static CAmount AmountA(int i) { return 200'000 + 100 * i; } // distinct amounts, so the sort order is known
    static CAmount AmountB(int j) { return 300'000 + 100 * j; }
    static CAmount AmountC(int k) { return 400'000 + 100 * k; }
    static CAmount AmountD(int m) { return 500'000 + 10 * m; }
    //! row_a[699] is first by amount (largest first), row_a[600] falls inside the selection.
    std::vector<COutPoint> Locked() const { return {row_a[699], row_a[600], row_b[19]}; }
};

//! One transaction paying every fixture coin, spending the height-1 coinbase (the regtest premine).
CMutableTransaction FundingTx(TestChain100Setup& test, AutoSelectFixture& f)
{
    const CTransactionRef& coinbase = test.m_coinbase_txns[0];
    CMutableTransaction mtx;
    mtx.vin.emplace_back(COutPoint{coinbase->GetHash(), 0});
    CAmount total{0};
    auto pay = [&](const CTxDestination& dest, CAmount value) {
        mtx.vout.emplace_back(value, GetScriptForDestination(dest));
        total += value;
    };
    for (int i = 0; i < 700; ++i) pay(PKHash(f.key_a.GetPubKey()), f.AmountA(i));
    for (int j = 0; j < 20; ++j) pay(PKHash(f.key_b.GetPubKey()), f.AmountB(j));
    for (int k = 0; k < 3; ++k) pay(WitnessV0KeyHash(f.key_c.GetPubKey()), f.AmountC(k));
    for (int m = 0; m < 1480; ++m) pay(WitnessV0KeyHash(f.key_d.GetPubKey()), f.AmountD(m));
    const CAmount fee{COIN / 100};
    assert(coinbase->vout[0].nValue > total + fee);
    mtx.vout.emplace_back(coinbase->vout[0].nValue - total - fee, GetScriptForDestination(PKHash(test.coinbaseKey.GetPubKey())));

    FillableSigningProvider keystore;
    keystore.AddKey(test.coinbaseKey);
    CCoinsView view;
    CCoinsViewCache cache(&view);
    AddCoins(cache, *coinbase, /*nHeight=*/1);
    Coin coin;
    assert(cache.GetCoin(mtx.vin[0].prevout, coin));
    std::map<COutPoint, Coin> coins{{mtx.vin[0].prevout, coin}};
    std::map<int, bilingual_str> errors;
    assert(SignTransaction(mtx, &keystore, coins, SIGHASH_ALL, errors));

    const uint256 txid{mtx.GetHash()};
    for (uint32_t n = 0; n < 700; ++n) f.row_a.emplace_back(txid, n);
    for (uint32_t n = 700; n < 720; ++n) f.row_b.emplace_back(txid, n);
    for (uint32_t n = 720; n < 723; ++n) f.row_c.emplace_back(txid, n);
    for (uint32_t n = 723; n < 2203; ++n) f.row_d.emplace_back(txid, n);
    return mtx;
}

std::shared_ptr<wallet::CWallet> SetupAutoSelectWallet(interfaces::Node& node, const AutoSelectFixture& f)
{
    std::shared_ptr<wallet::CWallet> wallet = std::make_shared<wallet::CWallet>(node.context()->chain.get(), "", CreateMockableWalletDatabase());
    wallet->LoadWallet();
    LOCK(wallet->cs_wallet);
    wallet->SetWalletFlag(WALLET_FLAG_DESCRIPTORS);
    wallet->SetupDescriptorScriptPubKeyMans();
    for (const CKey* key : {&f.key_a, &f.key_b, &f.key_c, &f.key_d}) {
        FlatSigningProvider provider;
        std::string error;
        std::unique_ptr<Descriptor> desc = Parse("combo(" + EncodeSecret(*key) + ")", provider, error, /*require_checksum=*/false);
        assert(desc);
        WalletDescriptor w_desc(std::move(desc), 0, 0, 1, 1);
        Assert(wallet->AddWalletDescriptor(w_desc, provider, "", false));
    }
    const auto [height, hash] = WITH_LOCK(node.context()->chainman->GetMutex(),
        return std::make_pair(node.context()->chainman->ActiveChain().Height(), node.context()->chainman->ActiveChain().Tip()->GetBlockHash()));
    wallet->SetLastBlockProcessed(height, hash);
    SyncUpWallet(wallet, node);
    for (const COutPoint& o : f.Locked()) wallet->LockCoin(o);
    wallet->SetBroadcastTransactions(true); // as SetupDescriptorsWallet does: a committed transaction enters the mempool
    return wallet;
}

QTreeWidgetItem* FindRow(QTreeWidget& tree, const CTxDestination& dest)
{
    const QString address = QString::fromStdString(EncodeDestination(dest));
    for (int i = 0; i < tree.topLevelItemCount(); ++i) {
        if (tree.topLevelItem(i)->text(3 /* address column */) == address) return tree.topLevelItem(i);
    }
    return nullptr;
}

COutPoint OutPointOf(const QTreeWidgetItem& coin) // the dialog's TxHashRole = Qt::UserRole, VOutRole = Qt::UserRole + 1
{
    return {uint256S(coin.data(3, Qt::UserRole).toString().toStdString()), coin.data(3, Qt::UserRole + 1).toUInt()};
}

int BytesLabel(const CoinControlDialog& dialog)
{
    return dialog.findChild<QLabel*>("labelCoinControlBytes")->text().remove(QString::fromUtf8(ASYMP_UTF8)).toInt();
}

//! Runs the auto-selector on `row` by name, so this file compiles without it (then this returns false).
bool AutoSelect(CoinControlDialog& dialog, QTreeWidgetItem* row)
{
    return QMetaObject::invokeMethod(&dialog, "selectCoinsUpToLimit", Q_ARG(QTreeWidgetItem*, row));
}

std::set<COutPoint> Selected(const wallet::CCoinControl& coin_control)
{
    const auto v{coin_control.ListSelected()};
    return {v.begin(), v.end()};
}

//! The first `n` unlocked row-A coins by amount: the test's own oracle for "the top of the list".
std::set<COutPoint> FirstUnlockedA(const AutoSelectFixture& f, size_t n, bool descending)
{
    std::vector<int> idx;
    for (int i = 0; i < 700; ++i) {
        if (i != 699 && i != 600) idx.push_back(i);
    }
    if (descending) std::reverse(idx.begin(), idx.end());
    std::set<COutPoint> r;
    for (size_t k = 0; k < n; ++k) r.insert(f.row_a[idx[k]]);
    return r;
}

//! Right-clicks `item` as the mouse does and runs `with_menu` while the menu is open, then closes it. False if the
//! click point does not land on `item`. Needs the dialog shown.
bool WithContextMenu(CoinControlDialog& dialog, QTreeWidgetItem* item, const std::function<void()>& with_menu)
{
    QTreeWidget* tree = dialog.findChild<QTreeWidget*>("treeWidget");
    tree->scrollToItem(item);
    const QPoint pos = tree->visualItemRect(item).center();
    if (tree->itemAt(pos) != item) return false;
    QMenu* menu = dialog.findChild<QMenu*>();
    bool ran{false};
    QTimer::singleShot(0, menu, [&] { with_menu(); ran = true; menu->close(); });
    Q_EMIT tree->customContextMenuRequested(pos); // showMenu(), which runs the menu's exec()
    return ran;
}

// Pins the Bytes label for both input branches, across the move of its size code into shared helpers.
void TestAutoSelectBytesLabel(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    for (const COutPoint& o : f.row_c) coin_control.Select(o);
    QCOMPARE(BytesLabel(*CreateInTreeMode(coin_control, walletModel, platformStyle)), 284); // 3 * (41 + 107 / 4) + 2 * 34 + 10 + 2 + 3
    coin_control.UnSelectAll();
    for (int j = 0; j < 19; ++j) coin_control.Select(f.row_b[j]);
    QCOMPARE(BytesLabel(*CreateInTreeMode(coin_control, walletModel, platformStyle)), 2890); // 148 * 19 + 2 * 34 + 10
}

void TestAutoSelectMenu(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QAction* action = dialog->findChild<QAction*>("selectUpToLimitAction");
    QVERIFY(action);
    QTreeWidgetItem* row = FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), PKHash(f.key_b.GetPubKey()));
    QVERIFY(row);
    bool on_row{false};
    QVERIFY(WithContextMenu(*dialog, row, [&] { on_row = action->isEnabled(); action->trigger(); }));
    QVERIFY(on_row);
    QCOMPARE(coin_control.ListSelected().size(), size_t{19}); // the action ran the selector on the clicked row
    row->setExpanded(true);
    QTreeWidgetItem* coin = row->child(row->child(0)->isDisabled() ? 1 : 0);
    bool on_coin{true};
    QVERIFY(WithContextMenu(*dialog, coin, [&] { on_coin = action->isEnabled(); }));
    QVERIFY(!on_coin);
}

// Expected counts, from the Bytes label's formula for compressed P2PKH inputs (148 each; outputs * 34 + 10) plus the
// selector's two terms (+2 above 252 inputs, +9 per output), against 100,000 vB:
//   no recipients -> 2 outputs: 675 (99,998; 676 -> 100,146)
//   63 recipients -> 64 outputs: 657, exactly 100,000 (with "<" it would be 656; without the +9, 660)
//   94 recipients -> 95 outputs: 647 (without the +2, 648; without the +9, 653)
void TestAutoSelectCountAtLimit(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    struct ClearPayAmounts { ~ClearPayAmounts() { CoinControlDialog::payAmounts.clear(); } } clear_on_exit; // also after a failed check
    struct Case { int recipients; size_t expected; };
    for (const Case c : {Case{0, 675}, Case{63, 657}, Case{94, 647}}) {
        CoinControlDialog::payAmounts.clear();
        for (int i = 0; i < c.recipients; ++i) CoinControlDialog::payAmounts.append(1000);
        wallet::CCoinControl coin_control;
        const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
        Show(*dialog);
        QTreeWidgetItem* row = FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), PKHash(f.key_a.GetPubKey()));
        QVERIFY(row);
        QVERIFY(AutoSelect(*dialog, row));
        QCOMPARE(coin_control.ListSelected().size(), c.expected);
        QCOMPARE(Selected(coin_control), FirstUnlockedA(f, c.expected, /*descending=*/true));
        QVERIFY(BytesLabel(*dialog) <= MAX_STANDARD_TX_WEIGHT / WITNESS_SCALE_FACTOR);
        if (c.recipients == 0) QCOMPARE(BytesLabel(*dialog), 99978); // 148 * 675 + 2 * 34 + 10
    }
}

void TestAutoSelectFewerThanLimit(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QTreeWidgetItem* row = FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), PKHash(f.key_b.GetPubKey()));
    QVERIFY(row);
    QVERIFY(AutoSelect(*dialog, row));
    QCOMPARE(Selected(coin_control), std::set<COutPoint>(f.row_b.begin(), f.row_b.begin() + 19)); // row_b[19] is locked
    QCOMPARE(BytesLabel(*dialog), 2890);
}

void TestAutoSelectFollowsSortOrder(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle); // by amount, largest first
    Show(*dialog);
    QTreeWidget* tree = dialog->findChild<QTreeWidget*>("treeWidget");
    QTreeWidgetItem* row = FindRow(*tree, PKHash(f.key_a.GetPubKey()));
    QVERIFY(row);
    QVERIFY(AutoSelect(*dialog, row));
    QCOMPARE(Selected(coin_control), FirstUnlockedA(f, 675, /*descending=*/true));
    Q_EMIT tree->header()->sectionClicked(1); // the amount column again: smallest first
    QCOMPARE(row->child(0)->data(1, Qt::UserRole).toLongLong(), qlonglong{f.AmountA(0)}); // the sort took
    QVERIFY(AutoSelect(*dialog, row));
    QCOMPARE(Selected(coin_control), FirstUnlockedA(f, 675, /*descending=*/false));
}

void TestAutoSelectSkipsLockedCoins(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QTreeWidgetItem* row = FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), PKHash(f.key_a.GetPubKey()));
    QVERIFY(row);
    QVERIFY(AutoSelect(*dialog, row));
    QVERIFY(!coin_control.IsSelected(f.row_a[699])); // locked, first in the list
    QVERIFY(!coin_control.IsSelected(f.row_a[600])); // locked, inside the selection
    QVERIFY(coin_control.IsSelected(f.row_a[599]));  // the walk went on past the locked coin
    QCOMPARE(coin_control.ListSelected().size(), size_t{675});
    for (int i = 0; i < row->childCount(); ++i) {
        if (row->child(i)->isDisabled()) QCOMPARE(row->child(i)->checkState(0), Qt::Unchecked);
    }
}

void TestAutoSelectClearsOtherTicks(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QTreeWidget* tree = dialog->findChild<QTreeWidget*>("treeWidget");
    QTreeWidgetItem* row_a = FindRow(*tree, PKHash(f.key_a.GetPubKey()));
    QTreeWidgetItem* row_b = FindRow(*tree, PKHash(f.key_b.GetPubKey()));
    QVERIFY(row_a && row_b);
    QVERIFY(row_a->childCount() > 0 && row_b->childCount() > 1); // arg: tree mode: each address row holds its coins
    row_b->child(1)->setCheckState(0, Qt::Checked);                       // a coin of another row
    row_a->child(row_a->childCount() - 1)->setCheckState(0, Qt::Checked); // a coin of this row, below the cut
    qApp->processEvents();
    const COutPoint b_tick{OutPointOf(*row_b->child(1))};
    const COutPoint a_tail{OutPointOf(*row_a->child(row_a->childCount() - 1))};
    QVERIFY(coin_control.IsSelected(b_tick) && coin_control.IsSelected(a_tail));
    const COutPoint stray{uint256::ONE, 7}; // a selection with no row
    coin_control.Select(stray);
    QVERIFY(AutoSelect(*dialog, row_a));
    QVERIFY(!coin_control.IsSelected(b_tick));
    QVERIFY(!coin_control.IsSelected(a_tail));
    QVERIFY(!coin_control.IsSelected(stray));
    QCOMPARE(row_b->checkState(0), Qt::Unchecked);
    QCOMPARE(coin_control.ListSelected().size(), size_t{675});
}

// The wallet's own transaction builder as an independent oracle: it signs the selection and keeps it under
// MAX_STANDARD_TX_WEIGHT; given all 698 unlocked coins of the row, it refuses the transaction as too large.
void TestAutoSelectResultIsStandard(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    struct ClearPayAmounts { ~ClearPayAmounts() { CoinControlDialog::payAmounts.clear(); } } clear_on_exit; // also after a failed check
    CoinControlDialog::payAmounts.clear();
    CoinControlDialog::payAmounts.append(1 * COIN); // one recipient plus change: the two outputs of the send below
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QVERIFY(AutoSelect(*dialog, FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), PKHash(f.key_a.GetPubKey()))));
    QCOMPARE(coin_control.ListSelected().size(), size_t{675});
    CKey payee;
    payee.MakeNewKey(true);
    const std::vector<wallet::CRecipient> pay{{PKHash(payee.GetPubKey()), 1 * COIN, /*fSubtractFeeFromAmount=*/false}};
    auto send = [&](const wallet::CCoinControl& coins) {
        wallet::CCoinControl c{coins};
        c.m_allow_other_inputs = false; // as the send page does when coins are ticked
        int change_pos{-1};
        CAmount fee{0};
        return walletModel.wallet().createTransaction(pay, c, /*sign=*/true, change_pos, fee);
    };
    const auto tx = send(coin_control);
    QVERIFY(tx);
    QCOMPARE((*tx)->vin.size(), size_t{675});
    wallet::CCoinControl all;
    for (int i = 0; i < 700; ++i) {
        if (i != 699 && i != 600) all.Select(f.row_a[i]);
    }
    const auto too_big = send(all);
    QVERIFY(!too_big);
    QVERIFY(util::ErrorString(too_big).original.find("too large") != std::string::npos);
}

// P2WPKH inputs are 41 + 107 / 4 + 1 = 68 bytes each in the estimate, so 68n + 2 * 34 + 10 + 2 + 2 + 2 * 9 <= 100,000
// gives 1,469 coins (99,992; 1,470 -> 100,060). The wallet signs those 1,469 under MAX_STANDARD_TX_WEIGHT (a P2WPKH
// input weighs at most 271 WU: 1,469 * 271 = 398,099) and refuses all 1,480 (401,080 WU) as too large.
void TestAutoSelectWitnessAtLimit(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    struct ClearPayAmounts { ~ClearPayAmounts() { CoinControlDialog::payAmounts.clear(); } } clear_on_exit; // also after a failed check
    CoinControlDialog::payAmounts.clear();
    CoinControlDialog::payAmounts.append(1 * COIN); // one recipient plus change: the two outputs of the send below
    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle);
    Show(*dialog);
    QVERIFY(AutoSelect(*dialog, FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), WitnessV0KeyHash(f.key_d.GetPubKey()))));
    QCOMPARE(coin_control.ListSelected().size(), size_t{1469});
    QVERIFY(BytesLabel(*dialog) <= MAX_STANDARD_TX_WEIGHT / WITNESS_SCALE_FACTOR);
    CKey payee;
    payee.MakeNewKey(true);
    const std::vector<wallet::CRecipient> pay{{PKHash(payee.GetPubKey()), 1 * COIN, /*fSubtractFeeFromAmount=*/false}};
    auto send = [&](const wallet::CCoinControl& coins) {
        wallet::CCoinControl c{coins};
        c.m_allow_other_inputs = false;
        int change_pos{-1};
        CAmount fee{0};
        return walletModel.wallet().createTransaction(pay, c, /*sign=*/true, change_pos, fee);
    };
    const auto tx = send(coin_control);
    QVERIFY(tx);
    QCOMPARE((*tx)->vin.size(), size_t{1469});
    wallet::CCoinControl all;
    for (const COutPoint& o : f.row_d) all.Select(o);
    const auto too_big = send(all);
    QVERIFY(!too_big);
    QVERIFY(util::ErrorString(too_big).original.find("too large") != std::string::npos);
}

// The selector skips unconfirmed coins. Five of row B's coins are consolidated into one output to row B's own address
// and left unconfirmed, as a consolidation waiting for a block is. A transaction that spent that output would be its
// unconfirmed child, and the mempool limits a transaction and its unconfirmed parents together to 101 kvB.
void TestAutoSelectSkipsUnconfirmedCoins(WalletModel& walletModel, const PlatformStyle* platformStyle, const AutoSelectFixture& f)
{
    const CTxDestination row_b_dest = PKHash(f.key_b.GetPubKey());
    wallet::CCoinControl consolidate;
    CAmount total{0};
    for (int j = 0; j < 5; ++j) {
        consolidate.Select(f.row_b[j]);
        total += f.AmountB(j);
    }
    consolidate.m_allow_other_inputs = false;
    const std::vector<wallet::CRecipient> pay{{row_b_dest, total, /*fSubtractFeeFromAmount=*/true}};
    int change_pos{-1};
    CAmount fee{0};
    const auto tx = walletModel.wallet().createTransaction(pay, consolidate, /*sign=*/true, change_pos, fee);
    QVERIFY(tx);
    QCOMPARE((*tx)->vout.size(), size_t{1});
    walletModel.wallet().commitTransaction(*tx, /*value_map=*/{}, /*order_form=*/{});
    const COutPoint unconfirmed{(*tx)->GetHash(), 0};

    wallet::CCoinControl coin_control;
    const auto dialog = CreateInTreeMode(coin_control, walletModel, platformStyle); // by amount, largest first
    Show(*dialog);
    QTreeWidgetItem* row = FindRow(*dialog->findChild<QTreeWidget*>("treeWidget"), row_b_dest);
    QVERIFY(row);
    QCOMPARE(row->childCount(), 16); // context: the 15 confirmed coins left and the consolidation's output,
    QVERIFY(OutPointOf(*row->child(0)) == unconfirmed); // listed first,
    QCOMPARE(row->child(0)->text(5 /* confirmations column */), QString("0")); // with no confirmations
    QVERIFY(AutoSelect(*dialog, row));
    QVERIFY(!coin_control.IsSelected(unconfirmed));
    QCOMPARE(Selected(coin_control), std::set<COutPoint>(f.row_b.begin() + 5, f.row_b.begin() + 19)); // row_b[19] is locked
}

void TestCoinControlAutoSelect(interfaces::Node& node)
{
    TestChain100Setup test;
    AutoSelectFixture f;
    f.key_a.MakeNewKey(true);
    f.key_b.MakeNewKey(true);
    f.key_c.MakeNewKey(true);
    f.key_d.MakeNewKey(true);
    test.CreateAndProcessBlock({FundingTx(test, f)}, GetScriptForRawPubKey(test.coinbaseKey.GetPubKey()));
    auto wallet_loader = interfaces::MakeWalletLoader(*test.m_node.chain, *Assert(test.m_node.args));
    test.m_node.wallet_loader = wallet_loader.get();
    node.setContext(&test.m_node);
    const std::shared_ptr<wallet::CWallet> wallet = SetupAutoSelectWallet(node, f);

    std::unique_ptr<const PlatformStyle> platformStyle(PlatformStyle::instantiate("other"));
    MiniGUI mini_gui(node, platformStyle.get());
    mini_gui.initModelForWallet(node, wallet, platformStyle.get());
    WalletModel& walletModel = *mini_gui.walletModel;
    QCOMPARE(walletModel.wallet().listCoins().size(), size_t{4}); // rows A, B, C and D reached the wallet

    CoinControlDialog::payAmounts.clear();
    CoinControlDialog::fSubtractFeeFromAmount = false;
    TestAutoSelectBytesLabel(walletModel, platformStyle.get(), f);
    TestAutoSelectMenu(walletModel, platformStyle.get(), f);
    TestAutoSelectCountAtLimit(walletModel, platformStyle.get(), f);
    TestAutoSelectFewerThanLimit(walletModel, platformStyle.get(), f);
    TestAutoSelectFollowsSortOrder(walletModel, platformStyle.get(), f);
    TestAutoSelectSkipsLockedCoins(walletModel, platformStyle.get(), f);
    TestAutoSelectClearsOtherTicks(walletModel, platformStyle.get(), f);
    TestAutoSelectResultIsStandard(walletModel, platformStyle.get(), f);
    TestAutoSelectWitnessAtLimit(walletModel, platformStyle.get(), f);
    TestAutoSelectSkipsUnconfirmedCoins(walletModel, platformStyle.get(), f); // last: it spends five of row B's coins
    CoinControlDialog::payAmounts.clear();
}
} // namespace

void WalletTests::walletTests()
{
#ifdef Q_OS_MACOS
    if (QApplication::platformName() == "minimal") {
        // Disable for mac on "minimal" platform to avoid crashes inside the Qt
        // framework when it tries to look up unimplemented cocoa functions,
        // and fails to handle returned nulls
        // (https://bugreports.qt.io/browse/QTBUG-49686).
        QWARN("Skipping WalletTests on mac build with 'minimal' platform set due to Qt bugs. To run AppTests, invoke "
              "with 'QT_QPA_PLATFORM=cocoa test_argentum-qt' on mac, or else use a linux or windows build.");
        return;
    }
#endif
    TestGUI(m_node);
}

void WalletTests::coinControlAutoSelectTests()
{
#ifdef Q_OS_MACOS
    if (QApplication::platformName() == "minimal") {
        QWARN("Skipping the coin control auto-selector tests on mac build with 'minimal' platform set due to Qt bugs.");
        return;
    }
#endif
    TestCoinControlAutoSelect(m_node);
}
