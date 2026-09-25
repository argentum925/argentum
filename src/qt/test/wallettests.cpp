// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <qt/test/wallettests.h>
#include <qt/test/util.h>

#include <wallet/coincontrol.h>
#include <interfaces/chain.h>
#include <interfaces/node.h>
#include <key_io.h>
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
#include <qt/transactiontablemodel.h>
#include <qt/transactionview.h>
#include <qt/walletmodel.h>
#include <script/solver.h>
#include <test/util/setup_common.h>
#include <validation.h>
#include <wallet/test/util.h>
#include <wallet/wallet.h>

#include <chrono>
#include <memory>

#include <QAbstractButton>
#include <QAction>
#include <QApplication>
#include <QCheckBox>
#include <QClipboard>
#include <QEvent>
#include <QObject>
#include <QPalette>
#include <QPointer>
#include <QPushButton>
#include <QRadioButton>
#include <QSettings>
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

    walletModel.wallet().unlockCoin(locked);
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
        QTreeWidgetItem* coin = dialog->findChild<QTreeWidget*>("treeWidget")->topLevelItem(0)->child(0);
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
    uint256 txid1 = SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 5 * COIN);
    uint256 txid2 = SendCoins(*wallet.get(), sendCoinsDialog, PKHash(), 10 * COIN);
    // Transaction table model updates on a QueuedConnection, so process events to ensure it's updated.
    qApp->processEvents();
    QCOMPARE(transactionTableModel->rowCount({}), 107);
    QVERIFY(FindTx(*transactionTableModel, txid1).isValid());
    QVERIFY(FindTx(*transactionTableModel, txid2).isValid());

    // Check current balance on OverviewPage
    OverviewPage overviewPage(platformStyle.get());
    overviewPage.setWalletModel(&walletModel);
    walletModel.pollBalanceChanged(); // Manual balance polling update
    CompareBalance(walletModel, walletModel.wallet().getBalance(), overviewPage.findChild<QLabel*>("labelBalance"));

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

    TestCoinControl(node, test);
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
