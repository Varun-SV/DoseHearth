import { useCallback, useEffect, useMemo, useState } from "react";
import {
  ApiError,
  api,
  type InventoryTransaction,
  type Medication,
  type StockLot,
} from "./api";
import { AddStockDialog, AdjustStockDialog } from "./forms";

function transactionLabel(kind: string): string {
  return ({
    purchase: "Stock received",
    consume: "Dose taken",
    adjust: "Adjustment",
    discard: "Discarded / damaged",
    expire: "Expired",
    correction: "Count correction",
  } as Record<string, string>)[kind] ?? kind;
}

function formatCalendarDate(value: string): string {
  return new Date(`${value}T12:00:00`).toLocaleDateString();
}

export function Inventory({
  medications,
  lots,
  canManage,
  onChanged,
}: {
  medications: Medication[];
  lots: StockLot[];
  canManage: boolean;
  onChanged: () => Promise<void>;
}) {
  const [adding, setAdding] = useState(false);
  const [adjusting, setAdjusting] = useState<StockLot | null>(null);
  const [transactions, setTransactions] = useState<InventoryTransaction[]>([]);
  const [error, setError] = useState<string | null>(null);

  const medicationsById = useMemo(
    () => new Map(medications.map((medication) => [medication.id, medication])),
    [medications],
  );

  const loadHistory = useCallback(async () => {
    if (!canManage) return;
    try {
      setTransactions(await api.inventoryTransactions());
      setError(null);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : "Could not load inventory history.");
    }
  }, [canManage]);

  useEffect(() => { void loadHistory(); }, [loadHistory]);

  async function changed() {
    await onChanged();
    await loadHistory();
  }

  return (
    <section className="content inventory-workspace">
      <div className="panel-heading standalone">
        <div>
          <p className="eyebrow">Recorded household stock</p>
          <h2>Inventory</h2>
          <p className="section-copy">
            Stock only changes after a confirmed dose or an explicit inventory transaction.
          </p>
        </div>
        {canManage && medications.length > 0 && (
          <button className="primary-button" type="button" onClick={() => setAdding(true)}>
            ＋ Add stock
          </button>
        )}
      </div>

      {error && <p className="form-error" role="alert">{error}</p>}

      <section className="panel padded">
        <div className="panel-heading"><div><h3>Stock lots</h3></div></div>
        <div className="table-wrap">
          {lots.length === 0 ? (
            <p className="empty-state">No stock recorded yet.</p>
          ) : (
            <table>
              <thead>
                <tr><th>Medication</th><th>Quantity</th><th>Batch</th><th>Expiry</th><th>Location</th><th /></tr>
              </thead>
              <tbody>
                {lots.map((lot) => {
                  const medication = medicationsById.get(lot.medication_id);
                  return (
                    <tr key={lot.id}>
                      <td><strong>{medication?.exact_wording ?? "Unknown medication"}</strong></td>
                      <td>{lot.quantity} {lot.canonical_unit}</td>
                      <td>{lot.batch_number ?? "—"}</td>
                      <td>{lot.expires_on ? formatCalendarDate(lot.expires_on) : "—"}</td>
                      <td>{lot.location ?? "—"}</td>
                      <td className="row-actions">
                        {canManage && (
                          <button type="button" onClick={() => setAdjusting(lot)}>Adjust</button>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      </section>

      {canManage && (
        <section className="panel padded inventory-history">
          <div className="panel-heading">
            <div>
              <h3>Inventory history</h3>
              <p className="section-copy">A chronological ledger of received, consumed, corrected, discarded, and expired stock.</p>
            </div>
            <button type="button" onClick={() => void loadHistory()}>Refresh</button>
          </div>
          <div className="table-wrap">
            {transactions.length === 0 ? (
              <p className="empty-state">No inventory transactions yet.</p>
            ) : (
              <table>
                <thead><tr><th>When</th><th>Medication</th><th>Action</th><th>Change</th><th>Count</th><th>By</th><th>Note</th></tr></thead>
                <tbody>
                  {transactions.map((transaction) => {
                    const medication = medicationsById.get(transaction.medication_id);
                    const delta = Number.parseFloat(transaction.quantity_delta);
                    return (
                      <tr key={transaction.id}>
                        <td>{new Date(transaction.occurred_at).toLocaleString()}</td>
                        <td>{medication?.exact_wording ?? "Unknown medication"}</td>
                        <td>{transactionLabel(transaction.transaction_type)}</td>
                        <td className={delta < 0 ? "stock-negative" : "stock-positive"}>
                          {delta > 0 ? "+" : ""}{transaction.quantity_delta} {transaction.canonical_unit}
                        </td>
                        <td>
                          {transaction.quantity_before !== null && transaction.quantity_after !== null
                            ? `${transaction.quantity_before} → ${transaction.quantity_after}`
                            : "Historical entry"}
                        </td>
                        <td>{transaction.actor_display_name ?? "System / older entry"}</td>
                        <td>{transaction.note ?? "—"}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}
          </div>
        </section>
      )}

      {adding && (
        <AddStockDialog
          medications={medications}
          onClose={() => setAdding(false)}
          onDone={() => { setAdding(false); void changed(); }}
        />
      )}
      {adjusting && medicationsById.get(adjusting.medication_id) && (
        <AdjustStockDialog
          lot={adjusting}
          medication={medicationsById.get(adjusting.medication_id)!}
          onClose={() => setAdjusting(null)}
          onDone={() => { setAdjusting(null); void changed(); }}
        />
      )}
    </section>
  );
}
