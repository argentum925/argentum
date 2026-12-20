// Copyright (c) 2009-2021 The Bitcoin Core developers
// Copyright (c) 2014-2025 The DigiByte Core developers
// Distributed under the MIT software license, see the accompanying
// file COPYING or http://www.opensource.org/licenses/mit-license.php.
#include <qt/transactionfilterproxy.h>

#include <qt/transactiontablemodel.h>
#include <qt/transactionrecord.h>

#include <algorithm>
#include <cstdlib>
#include <optional>

TransactionFilterProxy::TransactionFilterProxy(QObject* parent)
    : QSortFilterProxyModel(parent),
      m_search_string(),
      typeFilter(ALL_TYPES)
{
}

bool TransactionFilterProxy::filterAcceptsRow(int sourceRow, const QModelIndex &sourceParent) const
{
    QModelIndex index = sourceModel()->index(sourceRow, 0, sourceParent);

    int status = index.data(TransactionTableModel::StatusRole).toInt();
    if (!showInactive && status == TransactionStatus::Conflicted)
        return false;

    int type = index.data(TransactionTableModel::TypeRole).toInt();
    if (!(TYPE(type) & typeFilter))
        return false;

    bool involvesWatchAddress = index.data(TransactionTableModel::WatchonlyRole).toBool();
    if (involvesWatchAddress && watchOnlyFilter == WatchOnlyFilter_No)
        return false;
    if (!involvesWatchAddress && watchOnlyFilter == WatchOnlyFilter_Yes)
        return false;

    // arg: each lookup below is made only when its filter is set; an unset filter
    // passes every row. This runs for every row on each new block (the table marks
    // all rows changed, and the proxy re-filters them all), so with a large wallet
    // the unused lookups (date conversion, the label's wallet lock) kept the GUI
    // busy for the whole of a catch-up.
    if (dateFrom || dateTo) {
        QDateTime datetime = index.data(TransactionTableModel::DateRole).toDateTime();
        if (dateFrom && datetime < *dateFrom) return false;
        if (dateTo && datetime > *dateTo) return false;
    }

    if (!m_search_string.isEmpty()) {
        QString address = index.data(TransactionTableModel::AddressRole).toString();
        QString label = index.data(TransactionTableModel::LabelRole).toString();
        QString txid = index.data(TransactionTableModel::TxHashRole).toString();
        if (!address.contains(m_search_string, Qt::CaseInsensitive) &&
            !  label.contains(m_search_string, Qt::CaseInsensitive) &&
            !   txid.contains(m_search_string, Qt::CaseInsensitive)) {
            return false;
        }
    }

    if (minAmount > 0) {
        qint64 amount = llabs(index.data(TransactionTableModel::AmountRole).toLongLong());
        if (amount < minAmount)
            return false;
    }

    return true;
}

void TransactionFilterProxy::setDateRange(const std::optional<QDateTime>& from, const std::optional<QDateTime>& to)
{
    dateFrom = from;
    dateTo = to;
    invalidateFilter();
}

void TransactionFilterProxy::setSearchString(const QString &search_string)
{
    if (m_search_string == search_string) return;
    m_search_string = search_string;
    invalidateFilter();
}

void TransactionFilterProxy::setTypeFilter(quint32 modes)
{
    this->typeFilter = modes;
    invalidateFilter();
}

void TransactionFilterProxy::setMinAmount(const CAmount& minimum)
{
    this->minAmount = minimum;
    invalidateFilter();
}

void TransactionFilterProxy::setWatchOnlyFilter(WatchOnlyFilter filter)
{
    this->watchOnlyFilter = filter;
    invalidateFilter();
}

void TransactionFilterProxy::setShowInactive(bool _showInactive)
{
    this->showInactive = _showInactive;
    invalidateFilter();
}
