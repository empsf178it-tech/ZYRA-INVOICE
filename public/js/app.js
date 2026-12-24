let currentUser = null;
let cachedCustomers = [];
let cachedProducts = [];
let cachedInvoices = [];

function fmtMoney(val) {
  const sym = (currentUser && currentUser.currency_symbol) || "₹";
  return `${sym}${Number(val || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}

function statusBadge(status) {
  const s = (status || "").toLowerCase();
  if (s === "paid" || s === "active") return `<span class="badge badge-paid">${status}</span>`;
  if (s === "overdue") return `<span class="badge badge-overdue">${status}</span>`;
  if (s === "partially paid") return `<span class="badge badge-partially">${status}</span>`;
  if (s === "sent") return `<span class="badge badge-sent">${status}</span>`;
  return `<span class="badge badge-draft">${status}</span>`;
}

function showToast(msg) {
  const t = document.getElementById("toast");
  t.textContent = msg;
  t.classList.add("show");
  setTimeout(() => t.classList.remove("show"), 3200);
}

function openModal(id) {
  document.getElementById(id).classList.add("open");
}

function closeModal(id) {
  document.getElementById(id).classList.remove("open");
}

async function api(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  if (res.status === 401) {
    window.location.href = "/";
    throw new Error("Session expired");
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Request failed");
  return data;
}

// -------------------- Navigation --------------------

const viewTitles = {
  dashboard: "Dashboard",
  invoices: "Invoice Management",
  customers: "Customer Management",
  products: "Products & Services",
  quotes: "Quotes & Estimates",
  recurring: "Recurring Invoices",
  payments: "Payment Management",
  expenses: "Expenses",
  timetracking: "Time Tracking & Timesheets",
  reports: "Reports & Analytics",
  settings: "Business Profile & Settings",
};

function switchView(name) {
  document.querySelectorAll(".app-view").forEach((el) => (el.style.display = "none"));
  document.getElementById(`view-${name}`).style.display = "block";
  document.querySelectorAll(".nav-item[data-view]").forEach((el) => {
    el.classList.toggle("active", el.dataset.view === name);
  });
  document.getElementById("topbarTitle").textContent = viewTitles[name] || "ZYRA Invoice";
  document.getElementById("sidebar").classList.remove("open");

  if (name === "dashboard") loadDashboard();
  if (name === "invoices") loadInvoices();
  if (name === "customers") loadCustomers();
  if (name === "products") loadProducts();
  if (name === "quotes") loadQuotes();
  if (name === "recurring") loadRecurring();
  if (name === "payments") loadPayments();
  if (name === "expenses") loadExpenses();
  if (name === "timetracking") loadTimeLogs();
  if (name === "reports") loadReports();
  if (name === "settings") fillSettingsForm();
}

async function handleLogout() {
  await fetch("/api/auth/logout", { method: "POST" });
  window.location.href = "/";
}

// -------------------- Dashboard --------------------

async function loadDashboard() {
  try {
    const data = await api("/api/dashboard");
    renderDashboard(data);
  } catch (err) {
    showToast(err.message);
  }
}

function renderDashboard(data) {
    const s = data.summary || {};
    document.getElementById("kpiReceived").textContent = fmtMoney(s.total_received);
    document.getElementById("kpiBilledSub").textContent = `Total Billed: ${fmtMoney(s.total_billed)}`;
    document.getElementById("kpiTotalInv").textContent = s.total_invoices || 0;
    document.getElementById("kpiPaidInv").textContent = s.paid_invoices || 0;
    document.getElementById("kpiUnpaidInv").textContent = s.unpaid_invoices || 0;
    document.getElementById("kpiOutstandingSub").textContent = `Outstanding: ${fmtMoney(s.outstanding_amount)}`;

    // Monthly bar chart
    const chartEl = document.getElementById("monthlyChart");
    const monthly = data.monthly || [];
    if (monthly.length === 0) {
      chartEl.innerHTML = `<div class="empty-state" style="width:100%;">No invoice data yet.</div>`;
    } else {
      const maxVal = Math.max(...monthly.map((m) => Number(m.billed) || 0), 1);
      const barsHtml = monthly
        .map((m) => {
          const val = Number(m.billed) || 0;
          const pct = Math.max(8, Math.round((val / maxVal) * 100));
          return `
            <div class="bar-col" title="${m.month_label}: ${fmtMoney(val)}">
              <span class="bar-value">${fmtMoney(val)}</span>
              <div class="bar-track">
                <div class="bar-fill" style="height: ${pct}%;"></div>
              </div>
              <span class="bar-label">${m.month_label}</span>
            </div>
          `;
        })
        .join("");
      chartEl.innerHTML = `
        <div class="bar-gridlines" aria-hidden="true">
          <span></span><span></span><span></span><span></span>
        </div>
        ${barsHtml}
      `;
    }

    // Status breakdown
    const sbEl = document.getElementById("statusBreakdown");
    const sb = data.status_breakdown || [];
    if (sb.length === 0) {
      sbEl.innerHTML = `<div class="empty-state">No invoices yet.</div>`;
    } else {
      sbEl.innerHTML = sb
        .map(
          (row) => `
          <div style="display:flex; justify-content:space-between; align-items:center; padding:10px 0; border-bottom:1px solid var(--border);">
            <div>${statusBadge(row.status)} <span style="margin-left:8px; color:var(--text-muted);">${row.count} invoice(s)</span></div>
            <strong>${fmtMoney(row.amount)}</strong>
          </div>`
        )
        .join("");
    }

    // Recent invoices
    const riBody = document.getElementById("recentInvoicesBody");
    const ri = data.recent_invoices || [];
    riBody.innerHTML = ri.length
      ? ri
          .map(
            (i) => `
          <tr>
            <td><strong>${i.invoice_number}</strong></td>
            <td>${i.customer_business || i.customer_name}</td>
            <td>${fmtMoney(i.total_amount)}</td>
            <td>${statusBadge(i.status)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">No invoices yet.</td></tr>`;

    // Recent payments
    const rpBody = document.getElementById("recentPaymentsBody");
    const rp = data.recent_payments || [];
    rpBody.innerHTML = rp.length
      ? rp
          .map(
            (p) => `
          <tr>
            <td>${p.payment_date}</td>
            <td><strong>${p.invoice_number}</strong></td>
            <td>${p.payment_method}</td>
            <td style="color: var(--success); font-weight:600;">${fmtMoney(p.amount)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="4" class="empty-state">No payments recorded yet.</td></tr>`;

  loadRevenueLeaks();
}

async function loadRevenueLeaks() {
  const grid = document.getElementById("revenueLeakGrid");
  const badge = document.getElementById("leakTotalBadge");
  if (!grid || !badge) return;
  try {
    const d = await api("/api/revenue-leaks");
    const total = Number(d.total_recoverable || 0);
    badge.textContent = total > 0 ? `Recoverable: ${fmtMoney(total)}` : "No Leaks Detected";
    badge.className = `badge ${total > 0 ? "badge-overdue" : "badge-paid"}`;

    const tl = d.unbilled_time || {};
    const rec = d.due_recurring || {};
    const ov = d.overdue_invoices || {};
    const rising = d.rising_expenses || [];

    grid.innerHTML = `
      <div style="background:#fff; border:1px solid var(--border); border-radius:10px; padding:12px;">
        <div style="font-size:0.78rem; color:var(--text-muted); font-weight:600;">Unbilled Time Logs</div>
        <div style="font-size:1.15rem; font-weight:800; color:#EA580C; margin:4px 0;">${fmtMoney(tl.unbilled_amount || 0)}</div>
        <div style="font-size:0.8rem; color:var(--text-muted); margin-bottom:8px;">${Number(tl.total_hours || 0).toFixed(1)} hrs across ${tl.cnt || 0} log(s)</div>
        <button class="btn btn-outline btn-sm" onclick="switchView('timetracking')">Invoice Hours</button>
      </div>
      <div style="background:#fff; border:1px solid var(--border); border-radius:10px; padding:12px;">
        <div style="font-size:0.78rem; color:var(--text-muted); font-weight:600;">Due Recurring Profiles</div>
        <div style="font-size:1.15rem; font-weight:800; color:#1C2127; margin:4px 0;">${fmtMoney(rec.due_amount || 0)}</div>
        <div style="font-size:0.8rem; color:var(--text-muted); margin-bottom:8px;">${rec.cnt || 0} profile(s) ready to bill</div>
        <button class="btn btn-outline btn-sm" onclick="switchView('recurring')">Generate Now</button>
      </div>
      <div style="background:#fff; border:1px solid var(--border); border-radius:10px; padding:12px;">
        <div style="font-size:0.78rem; color:var(--text-muted); font-weight:600;">Overdue Balances</div>
        <div style="font-size:1.15rem; font-weight:800; color:var(--danger); margin:4px 0;">${fmtMoney(ov.overdue_amount || 0)}</div>
        <div style="font-size:0.8rem; color:var(--text-muted); margin-bottom:8px;">${ov.cnt || 0} overdue invoice(s)</div>
        <button class="btn btn-outline btn-sm" onclick="switchView('invoices')">Collect Now</button>
      </div>
      <div style="background:#fff; border:1px solid var(--border); border-radius:10px; padding:12px;">
        <div style="font-size:0.78rem; color:var(--text-muted); font-weight:600;">Rising Expenses &amp; Proposals</div>
        <div style="font-size:1.15rem; font-weight:800; color:#1C2127; margin:4px 0;">${rising.length} Alert(s) • ${d.pending_negotiations || 0} Proposal(s)</div>
        <div style="font-size:0.8rem; color:var(--text-muted); margin-bottom:8px;">${rising.length ? `Top spike: ${rising[0].category}` : "Expenses stable this month"}</div>
        <button class="btn btn-outline btn-sm" onclick="switchView('${d.pending_negotiations ? "invoices" : "expenses"}')">Review</button>
      </div>
    `;
  } catch (err) {
    badge.textContent = "Unavailable";
  }
}

// -------------------- Customers --------------------

async function loadCustomers() {
  const search = encodeURIComponent(document.getElementById("custSearch").value || "");
  const status = encodeURIComponent(document.getElementById("custStatusFilter").value || "");
  const data = await api(`/api/customers?search=${search}&status=${status}`);
  cachedCustomers = data.customers || [];

  const body = document.getElementById("customersTableBody");
  body.innerHTML = cachedCustomers.length
    ? cachedCustomers
        .map(
          (c) => `
        <tr style="cursor:pointer;" onclick="viewCustomerDetails(${c.id})">
          <td>
            <strong>${c.business_name || c.name}</strong>
            ${c.business_name ? `<div style="font-size:0.8rem; color:var(--text-muted);">${c.name}</div>` : ""}
          </td>
          <td>${c.email || "—"}</td>
          <td>${c.phone || "—"}</td>
          <td>${c.invoice_count || 0}</td>
          <td><strong>${fmtMoney(c.outstanding_balance)}</strong></td>
          <td>${statusBadge(c.status)}</td>
          <td class="actions-cell" onclick="event.stopPropagation()">
            <button class="btn btn-outline btn-sm" onclick="viewCustomerDetails(${c.id})">Details</button>
            <button class="btn btn-outline btn-sm" onclick="editCustomer(${c.id})">Edit</button>
            <button class="btn btn-ghost btn-sm" onclick="toggleArchiveCustomer(${c.id})">${c.status === "Active" ? "Archive" : "Restore"}</button>
          </td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="empty-state">No customers found. Click "+ Add Customer" to create one.</td></tr>`;
}

function openCustomerModal() {
  document.getElementById("customerModalTitle").textContent = "Add Customer";
  document.getElementById("custId").value = "";
  document.getElementById("custName").value = "";
  document.getElementById("custBusiness").value = "";
  document.getElementById("custEmail").value = "";
  document.getElementById("custPhone").value = "";
  document.getElementById("custGst").value = "";
  document.getElementById("custAddress").value = "";
  openModal("customerModal");
}

function editCustomer(id) {
  const c = cachedCustomers.find((x) => x.id === id);
  if (!c) return;
  document.getElementById("customerModalTitle").textContent = "Edit Customer";
  document.getElementById("custId").value = c.id;
  document.getElementById("custName").value = c.name || "";
  document.getElementById("custBusiness").value = c.business_name || "";
  document.getElementById("custEmail").value = c.email || "";
  document.getElementById("custPhone").value = c.phone || "";
  document.getElementById("custGst").value = c.gst_number || "";
  document.getElementById("custAddress").value = c.billing_address || "";
  openModal("customerModal");
}

async function saveCustomer(e) {
  e.preventDefault();
  const id = document.getElementById("custId").value;
  const payload = {
    name: document.getElementById("custName").value,
    business_name: document.getElementById("custBusiness").value,
    email: document.getElementById("custEmail").value,
    phone: document.getElementById("custPhone").value,
    gst_number: document.getElementById("custGst").value,
    billing_address: document.getElementById("custAddress").value,
  };
  try {
    if (id) {
      await api(`/api/customers/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Customer updated.");
    } else {
      await api("/api/customers", { method: "POST", body: JSON.stringify(payload) });
      showToast("Customer added.");
    }
    closeModal("customerModal");
    loadCustomers();
  } catch (err) {
    showToast(err.message);
  }
}

async function toggleArchiveCustomer(id) {
  await api(`/api/customers/${id}/archive`, { method: "PATCH" });
  showToast("Customer status updated.");
  loadCustomers();
}

async function viewCustomerDetails(id) {
  const c = cachedCustomers.find((x) => x.id === id);
  const titleName = c ? (c.business_name || c.name) : "Customer";
  document.getElementById("custHistoryTitle").textContent = `Customer Details — ${titleName}`;
  document.getElementById("custHistoryBody").innerHTML = `<div class="empty-state">Loading details...</div>`;
  openModal("custHistoryModal");

  const data = await api(`/api/customers/${id}/invoices`);
  const list = data.invoices || [];

  const detailsHtml = c
    ? `
      <div style="background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius-sm); padding: 14px 16px; margin-bottom: 16px;">
        <div style="display:flex; justify-content:space-between; align-items:flex-start; gap:12px; margin-bottom:10px;">
          <div>
            <div style="font-size:1.05rem; font-weight:700;">${c.business_name || c.name}</div>
            ${c.business_name ? `<div style="font-size:0.86rem; color:var(--text-muted);">Contact: ${c.name}</div>` : ""}
          </div>
          <div style="display:flex; align-items:center; gap:8px;">
            ${statusBadge(c.status)}
            <button class="btn btn-outline btn-sm" onclick="closeModal('custHistoryModal'); editCustomer(${c.id});">Edit</button>
          </div>
        </div>
        <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(180px, 1fr)); gap:10px; font-size:0.88rem;">
          <div><span style="color:var(--text-muted);">Email:</span><br><strong>${c.email || "—"}</strong></div>
          <div><span style="color:var(--text-muted);">Phone:</span><br><strong>${c.phone || "—"}</strong></div>
          <div><span style="color:var(--text-muted);">GST / Tax ID:</span><br><strong>${c.gst_number || "—"}</strong></div>
          <div><span style="color:var(--text-muted);">Outstanding:</span><br><strong style="color:var(--warning);">${fmtMoney(c.outstanding_balance)}</strong></div>
        </div>
        <div style="margin-top:10px; font-size:0.88rem;">
          <span style="color:var(--text-muted);">Billing Address:</span><br>
          <strong>${(c.billing_address || "—").replace(/\n/g, "<br>")}</strong>
        </div>
      </div>`
    : "";

  const historyHtml = list.length
    ? `<div style="font-weight:700; margin-bottom:8px;">Invoice History (${list.length})</div>
       <table><thead><tr><th>Invoice #</th><th>Date</th><th>Total</th><th>Paid</th><th>Status</th></tr></thead><tbody>` +
      list
        .map(
          (i) =>
            `<tr><td><strong>${i.invoice_number}</strong></td><td>${i.invoice_date}</td><td>${fmtMoney(i.total_amount)}</td><td>${fmtMoney(i.paid_amount)}</td><td>${statusBadge(i.status)}</td></tr>`
        )
        .join("") +
      `</tbody></table>`
    : `<div class="empty-state">No invoices for this customer yet.</div>`;

  document.getElementById("custHistoryBody").innerHTML = detailsHtml + historyHtml;
}

async function viewCustomerHistory(id, name) {
  return viewCustomerDetails(id);
}

// -------------------- Products & Services --------------------

async function loadProducts() {
  const search = encodeURIComponent(document.getElementById("prodSearch").value || "");
  const status = encodeURIComponent(document.getElementById("prodStatusFilter").value || "");
  const itemType = encodeURIComponent(document.getElementById("prodTypeFilter")?.value || "");
  const data = await api(`/api/products?search=${search}&status=${status}&item_type=${itemType}`);
  cachedProducts = data.products || [];

  const body = document.getElementById("productsTableBody");
  body.innerHTML = cachedProducts.length
    ? cachedProducts
        .map(
          (p) => `
        <tr>
          <td><strong>${p.name}</strong><div style="font-size:0.8rem; color:var(--text-muted);">${p.description || ""}</div></td>
          <td><span class="badge ${p.item_type === "Product" ? "badge-sent" : "badge-paid"}">${p.item_type || "Service"}</span></td>
          <td>${p.item_code || "—"}</td>
          <td>${p.hsn_sac || "—"}</td>
          <td>${fmtMoney(p.unit_price)}</td>
          <td>${p.unit_of_measure || "Unit"}</td>
          <td>${Number(p.tax_rate)}%</td>
          <td>${p.stock_qty !== null && p.stock_qty !== undefined ? Number(p.stock_qty) : "—"}</td>
          <td>${statusBadge(p.status)}</td>
          <td class="actions-cell">
            <button class="btn btn-outline btn-sm" onclick="editProduct(${p.id})">Edit</button>
            <button class="btn btn-ghost btn-sm" onclick="duplicateProduct(${p.id})">Duplicate</button>
            <button class="btn btn-ghost btn-sm" onclick="toggleArchiveProduct(${p.id})">${p.status === "Active" ? "Archive" : "Restore"}</button>
            <button class="btn btn-ghost btn-sm" style="color:var(--danger);" onclick="deleteProduct(${p.id})">Delete</button>
          </td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="10" class="empty-state">No products or services found.</td></tr>`;
}

function openProductModal() {
  document.getElementById("productModalTitle").textContent = "Add Product / Service";
  document.getElementById("prodId").value = "";
  document.getElementById("prodName").value = "";
  document.getElementById("prodType").value = "Service";
  document.getElementById("prodCode").value = "";
  document.getElementById("prodHsnSac").value = "";
  document.getElementById("prodPrice").value = "";
  document.getElementById("prodUnit").value = "Unit";
  document.getElementById("prodTax").value = "18";
  document.getElementById("prodStock").value = "";
  document.getElementById("prodDesc").value = "";
  openModal("productModal");
}

function editProduct(id) {
  const p = cachedProducts.find((x) => x.id === id);
  if (!p) return;
  document.getElementById("productModalTitle").textContent = "Edit Product / Service";
  document.getElementById("prodId").value = p.id;
  document.getElementById("prodName").value = p.name || "";
  document.getElementById("prodType").value = p.item_type || "Service";
  document.getElementById("prodCode").value = p.item_code || "";
  document.getElementById("prodHsnSac").value = p.hsn_sac || "";
  document.getElementById("prodPrice").value = p.unit_price;
  document.getElementById("prodUnit").value = p.unit_of_measure || "Unit";
  document.getElementById("prodTax").value = p.tax_rate;
  document.getElementById("prodStock").value = p.stock_qty !== null && p.stock_qty !== undefined ? p.stock_qty : "";
  document.getElementById("prodDesc").value = p.description || "";
  openModal("productModal");
}

function duplicateProduct(id) {
  const p = cachedProducts.find((x) => x.id === id);
  if (!p) return;
  document.getElementById("productModalTitle").textContent = "Duplicate Product / Service";
  document.getElementById("prodId").value = "";
  document.getElementById("prodName").value = `${p.name} (Copy)`;
  document.getElementById("prodType").value = p.item_type || "Service";
  document.getElementById("prodCode").value = p.item_code ? `${p.item_code}-COPY` : "";
  document.getElementById("prodHsnSac").value = p.hsn_sac || "";
  document.getElementById("prodPrice").value = p.unit_price;
  document.getElementById("prodUnit").value = p.unit_of_measure || "Unit";
  document.getElementById("prodTax").value = p.tax_rate;
  document.getElementById("prodStock").value = p.stock_qty !== null && p.stock_qty !== undefined ? p.stock_qty : "";
  document.getElementById("prodDesc").value = p.description || "";
  openModal("productModal");
}

async function saveProduct(e) {
  e.preventDefault();
  const id = document.getElementById("prodId").value;
  const stockVal = document.getElementById("prodStock").value;
  const payload = {
    name: document.getElementById("prodName").value,
    item_type: document.getElementById("prodType").value,
    item_code: document.getElementById("prodCode").value,
    hsn_sac: document.getElementById("prodHsnSac").value,
    unit_price: document.getElementById("prodPrice").value,
    unit_of_measure: document.getElementById("prodUnit").value,
    tax_rate: document.getElementById("prodTax").value,
    stock_qty: stockVal === "" ? null : stockVal,
    description: document.getElementById("prodDesc").value,
  };
  try {
    if (id) {
      await api(`/api/products/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Item updated.");
    } else {
      await api("/api/products", { method: "POST", body: JSON.stringify(payload) });
      showToast("Item added.");
    }
    closeModal("productModal");
    loadProducts();
  } catch (err) {
    showToast(err.message);
  }
}

async function toggleArchiveProduct(id) {
  await api(`/api/products/${id}/archive`, { method: "PATCH" });
  showToast("Item status updated.");
  loadProducts();
}

async function deleteProduct(id) {
  if (!confirm("Permanently delete this product/service?")) return;
  try {
    await api(`/api/products/${id}`, { method: "DELETE" });
    showToast("Item deleted.");
    loadProducts();
  } catch (err) {
    showToast(err.message);
  }
}

// -------------------- Invoices --------------------

async function loadInvoices() {
  const search = encodeURIComponent(document.getElementById("invSearch").value || "");
  const status = encodeURIComponent(document.getElementById("invStatusFilter").value || "");
  const data = await api(`/api/invoices?search=${search}&status=${status}`);
  cachedInvoices = data.invoices || [];

  const body = document.getElementById("invoicesTableBody");
  body.innerHTML = cachedInvoices.length
    ? cachedInvoices
        .map(
          (i) => `
        <tr>
          <td style="white-space:nowrap;"><strong>${i.invoice_number}</strong></td>
          <td>${i.customer_business || i.customer_name}</td>
          <td style="white-space:nowrap;">${i.invoice_date}</td>
          <td style="white-space:nowrap;">${i.due_date}</td>
          <td style="white-space:nowrap;"><strong>${fmtMoney(i.total_amount)}</strong></td>
          <td style="white-space:nowrap;">${fmtMoney(i.paid_amount)}</td>
          <td style="white-space:nowrap;">${statusBadge(i.status)}</td>
          <td class="actions-cell">
            <a class="btn btn-navy btn-sm" href="/api/invoices/${i.id}/pdf" target="_blank">PDF</a>
            <button class="btn btn-outline btn-sm" onclick="openShareInvoice(${i.id}, '${i.invoice_number}')">Share</button>
            <button class="btn btn-outline btn-sm" title="Proof of Work & Negotiation Room" onclick="openCollabModal(${i.id}, '${i.invoice_number}')">Proof</button>
            <button class="btn btn-outline btn-sm" onclick="editInvoice(${i.id})">Edit</button>
            ${i.status !== "Paid"
              ? `<button class="btn btn-outline btn-sm" onclick="openPaymentModal(${i.id})">Pay</button>`
              : `<button class="btn btn-outline btn-sm" tabindex="-1" aria-hidden="true" style="visibility:hidden; pointer-events:none;">Pay</button>`}
            <button class="btn btn-danger btn-sm" onclick="deleteInvoice(${i.id})">Del</button>
          </td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="8" class="empty-state">No invoices found. Click "+ New Invoice" to create one.</td></tr>`;
}

async function _ensureCustomersAndProducts() {
  const [cData, pData] = await Promise.all([
    api("/api/customers?status=Active"),
    api("/api/products?status=Active"),
  ]);
  cachedCustomers = cData.customers || [];
  cachedProducts = pData.products || [];
}

async function openInvoiceModal() {
  await _ensureCustomersAndProducts();
  if (cachedCustomers.length === 0) {
    showToast("Please add at least one customer first.");
    switchView("customers");
    openCustomerModal();
    return;
  }

  document.getElementById("invoiceModalTitle").textContent = "Create Invoice";
  document.getElementById("invId").value = "";

  const custSel = document.getElementById("invCustomer");
  custSel.innerHTML = cachedCustomers
    .map((c) => `<option value="${c.id}">${c.business_name ? `${c.business_name} (${c.name})` : c.name}</option>`)
    .join("");

  const nextNum = await api("/api/invoices/next-number");
  document.getElementById("invNumber").value = nextNum.invoice_number;

  const today = new Date();
  const due = new Date(today.getTime() + 15 * 86400000);
  document.getElementById("invDate").value = today.toISOString().slice(0, 10);
  document.getElementById("invDueDate").value = due.toISOString().slice(0, 10);
  document.getElementById("invTerms").value = (currentUser && currentUser.default_payment_terms) || "Net 15";
  document.getElementById("invStatus").value = "Sent";
  document.getElementById("invDiscount").value = "0";
  document.getElementById("invNotes").value = "Thank you for your business!";

  document.getElementById("invoiceItemsBody").innerHTML = "";
  addInvoiceItemRow();
  recalcInvoicePreview();
  openModal("invoiceModal");
}

async function editInvoice(id) {
  await _ensureCustomersAndProducts();
  const data = await api(`/api/invoices/${id}`);
  const inv = data.invoice;

  document.getElementById("invoiceModalTitle").textContent = `Edit Invoice ${inv.invoice_number}`;
  document.getElementById("invId").value = inv.id;

  const custSel = document.getElementById("invCustomer");
  custSel.innerHTML = cachedCustomers
    .map((c) => `<option value="${c.id}">${c.business_name ? `${c.business_name} (${c.name})` : c.name}</option>`)
    .join("");
  custSel.value = inv.customer_id;

  document.getElementById("invNumber").value = inv.invoice_number;
  document.getElementById("invDate").value = inv.invoice_date;
  document.getElementById("invDueDate").value = inv.due_date;
  document.getElementById("invTerms").value = inv.payment_terms || "Net 15";
  document.getElementById("invStatus").value = inv.status === "Draft" ? "Draft" : "Sent";
  document.getElementById("invDiscount").value = inv.discount_amount || 0;
  document.getElementById("invNotes").value = inv.notes || "";

  const tbody = document.getElementById("invoiceItemsBody");
  tbody.innerHTML = "";
  (data.items || []).forEach((it) => addInvoiceItemRow(it));
  recalcInvoicePreview();
  openModal("invoiceModal");
}

function addInvoiceItemRow(item = null) {
  const tbody = document.getElementById("invoiceItemsBody");
  const tr = document.createElement("tr");
  const prodOpts =
    `<option value="">-- Custom --</option>` +
    cachedProducts
      .map((p) => `<option value="${p.id}" ${item && item.product_id == p.id ? "selected" : ""}>${p.name}</option>`)
      .join("");

  tr.innerHTML = `
    <td><select class="form-control item-prod" onchange="onSelectProductRow(this)">${prodOpts}</select></td>
    <td><input type="text" class="form-control item-desc" required value="${item ? item.description : ""}" placeholder="Service / Item" /></td>
    <td><input type="number" step="0.01" min="0.01" class="form-control item-qty" value="${item ? item.quantity : 1}" oninput="recalcInvoicePreview()" /></td>
    <td><input type="number" step="0.01" min="0" class="form-control item-price" value="${item ? item.unit_price : 0}" oninput="recalcInvoicePreview()" /></td>
    <td><input type="number" step="0.01" min="0" class="form-control item-tax" value="${item ? item.tax_rate : 18}" oninput="recalcInvoicePreview()" /></td>
    <td><button type="button" class="btn btn-danger btn-sm" onclick="this.closest('tr').remove(); recalcInvoicePreview();">✕</button></td>
  `;
  tbody.appendChild(tr);
}

function onSelectProductRow(selectEl) {
  const pid = Number(selectEl.value);
  const tr = selectEl.closest("tr");
  const prod = cachedProducts.find((p) => p.id === pid);
  if (prod) {
    tr.querySelector(".item-desc").value = prod.name;
    tr.querySelector(".item-price").value = prod.unit_price;
    tr.querySelector(".item-tax").value = prod.tax_rate;
    recalcInvoicePreview();
  }
}

function recalcInvoicePreview() {
  let subtotal = 0;
  let tax = 0;
  document.querySelectorAll("#invoiceItemsBody tr").forEach((tr) => {
    const qty = Number(tr.querySelector(".item-qty").value) || 0;
    const price = Number(tr.querySelector(".item-price").value) || 0;
    const taxRate = Number(tr.querySelector(".item-tax").value) || 0;
    const base = qty * price;
    subtotal += base;
    tax += base * (taxRate / 100);
  });
  const discount = Number(document.getElementById("invDiscount").value) || 0;
  const total = Math.max(0, subtotal - discount + tax);
  document.getElementById("prevSubtotal").textContent = fmtMoney(subtotal);
  document.getElementById("prevTax").textContent = fmtMoney(tax);
  document.getElementById("prevTotal").textContent = fmtMoney(total);
}

async function saveInvoice(e) {
  e.preventDefault();
  const id = document.getElementById("invId").value;
  const items = [];
  document.querySelectorAll("#invoiceItemsBody tr").forEach((tr) => {
    const desc = tr.querySelector(".item-desc").value.trim();
    if (!desc) return;
    items.push({
      product_id: tr.querySelector(".item-prod").value || null,
      description: desc,
      quantity: Number(tr.querySelector(".item-qty").value) || 1,
      unit_price: Number(tr.querySelector(".item-price").value) || 0,
      tax_rate: Number(tr.querySelector(".item-tax").value) || 0,
    });
  });

  if (items.length === 0) {
    showToast("Add at least one line item.");
    return;
  }

  const payload = {
    customer_id: Number(document.getElementById("invCustomer").value),
    invoice_number: document.getElementById("invNumber").value,
    invoice_date: document.getElementById("invDate").value,
    due_date: document.getElementById("invDueDate").value,
    payment_terms: document.getElementById("invTerms").value,
    status: document.getElementById("invStatus").value,
    discount_amount: Number(document.getElementById("invDiscount").value) || 0,
    notes: document.getElementById("invNotes").value,
    items,
  };

  try {
    if (id) {
      await api(`/api/invoices/${id}`, { method: "PUT", body: JSON.stringify(payload) });
      showToast("Invoice updated.");
    } else {
      await api("/api/invoices", { method: "POST", body: JSON.stringify(payload) });
      showToast("Invoice created.");
    }
    closeModal("invoiceModal");
    loadInvoices();
    loadDashboard();
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteInvoice(id) {
  if (!confirm("Delete this invoice and its payments?")) return;
  await api(`/api/invoices/${id}`, { method: "DELETE" });
  showToast("Invoice deleted.");
  loadInvoices();
}

// -------------------- Payments --------------------

async function loadPayments() {
  const search = encodeURIComponent(document.getElementById("paySearch").value || "");
  const method = encodeURIComponent(document.getElementById("payMethodFilter").value || "");
  const data = await api(`/api/payments?search=${search}&method=${method}`);
  const list = data.payments || [];

  const body = document.getElementById("paymentsTableBody");
  body.innerHTML = list.length
    ? list
        .map(
          (p) => `
        <tr>
          <td>${p.payment_date}</td>
          <td><strong>${p.invoice_number}</strong></td>
          <td>${p.customer_business || p.customer_name}</td>
          <td>${p.payment_method}</td>
          <td>${p.reference_number || "—"}</td>
          <td style="color: var(--success); font-weight:600;">${fmtMoney(p.amount)}</td>
          <td><button class="btn btn-danger btn-sm" onclick="deletePayment(${p.id})">Delete</button></td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="empty-state">No payments recorded yet.</td></tr>`;
}

async function openPaymentModal(preselectInvoiceId = null) {
  const data = await api("/api/invoices");
  cachedInvoices = data.invoices || [];
  const unpaid = cachedInvoices.filter((i) => i.status !== "Paid");
  if (unpaid.length === 0) {
    showToast("All invoices are already paid.");
    return;
  }

  const sel = document.getElementById("payInvoice");
  sel.innerHTML = unpaid
    .map((i) => {
      const bal = Math.max(0, Number(i.total_amount) - Number(i.paid_amount));
      return `<option value="${i.id}" data-balance="${bal}" ${preselectInvoiceId == i.id ? "selected" : ""}>${i.invoice_number} — ${i.customer_business || i.customer_name} (Bal: ${fmtMoney(bal)})</option>`;
    })
    .join("");

  document.getElementById("payDate").value = new Date().toISOString().slice(0, 10);
  document.getElementById("payRef").value = "";
  document.getElementById("payNotes").value = "";
  onPaymentInvoiceChange();
  openModal("paymentModal");
}

function onPaymentInvoiceChange() {
  const sel = document.getElementById("payInvoice");
  const opt = sel.options[sel.selectedIndex];
  if (opt) {
    document.getElementById("payAmount").value = Number(opt.dataset.balance || 0).toFixed(2);
  }
}

async function savePayment(e) {
  e.preventDefault();
  const payload = {
    invoice_id: Number(document.getElementById("payInvoice").value),
    payment_date: document.getElementById("payDate").value,
    amount: Number(document.getElementById("payAmount").value),
    payment_method: document.getElementById("payMethod").value,
    reference_number: document.getElementById("payRef").value,
    notes: document.getElementById("payNotes").value,
  };
  try {
    await api("/api/payments", { method: "POST", body: JSON.stringify(payload) });
    showToast("Payment recorded and invoice updated.");
    closeModal("paymentModal");
    loadPayments();
    loadInvoices();
    loadDashboard();
  } catch (err) {
    showToast(err.message);
  }
}

async function deletePayment(id) {
  if (!confirm("Delete this payment record? The invoice balance will be recalculated.")) return;
  await api(`/api/payments/${id}`, { method: "DELETE" });
  showToast("Payment deleted.");
  loadPayments();
}

// -------------------- Settings --------------------

function fillSettingsForm() {
  if (!currentUser) return;
  document.getElementById("setFullName").value = currentUser.full_name || "";
  document.getElementById("setBizName").value = currentUser.business_name || "";
  document.getElementById("setPhone").value = currentUser.phone || "";
  document.getElementById("setGst").value = currentUser.gst_number || "";
  document.getElementById("setAddress").value = currentUser.business_address || "";
  document.getElementById("setPrefix").value = currentUser.invoice_prefix || "INV-";
  document.getElementById("setTerms").value = currentUser.default_payment_terms || "Net 15";
  document.getElementById("setCurrency").value = currentUser.currency || "INR";
  document.getElementById("setCurrencySymbol").value = currentUser.currency_symbol || "₹";
  document.getElementById("setLogoData").value = currentUser.logo_data || "";
  document.getElementById("setLogoPreview").src = currentUser.logo_data || "/img/zyra-logo.jpg";
}

function onSelectBizLogo(e) {
  const file = e.target.files && e.target.files[0];
  if (!file) return;
  if (file.size > 512 * 1024) {
    showToast("Logo image must be under 500 KB.");
    e.target.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    document.getElementById("setLogoData").value = reader.result;
    document.getElementById("setLogoPreview").src = reader.result;
  };
  reader.readAsDataURL(file);
}

function clearBizLogo() {
  document.getElementById("setLogoData").value = "";
  document.getElementById("setLogoFile").value = "";
  document.getElementById("setLogoPreview").src = "/img/zyra-logo.jpg";
}

function syncCurrencySymbol() {
  const map = { INR: "₹", USD: "$", EUR: "€", GBP: "£" };
  const code = document.getElementById("setCurrency").value;
  document.getElementById("setCurrencySymbol").value = map[code] || "₹";
}

async function saveSettings(e) {
  e.preventDefault();
  const payload = {
    full_name: document.getElementById("setFullName").value,
    business_name: document.getElementById("setBizName").value,
    phone: document.getElementById("setPhone").value,
    gst_number: document.getElementById("setGst").value,
    business_address: document.getElementById("setAddress").value,
    invoice_prefix: document.getElementById("setPrefix").value,
    default_payment_terms: document.getElementById("setTerms").value,
    currency: document.getElementById("setCurrency").value,
    currency_symbol: document.getElementById("setCurrencySymbol").value,
    logo_data: document.getElementById("setLogoData").value,
  };
  await api("/api/auth/profile", { method: "PUT", body: JSON.stringify(payload) });
  const me = await api("/api/auth/me");
  currentUser = me.user;
  document.getElementById("userBizLabel").textContent = currentUser.business_name;
  document.getElementById("settingsAlert").innerHTML = `<div class="alert alert-success">Settings saved!</div>`;
  showToast("Business profile updated.");
}

// -------------------- Shared Item Row Helper --------------------

function addGenericItemRow(tbodyId) {
  const tbody = document.getElementById(tbodyId);
  const tr = document.createElement("tr");
  const prodOpts =
    `<option value="">-- Custom --</option>` +
    cachedProducts.map((p) => `<option value="${p.id}">${p.name}</option>`).join("");
  tr.innerHTML = `
    <td><select class="form-control item-prod" onchange="onSelectGenericProductRow(this)">${prodOpts}</select></td>
    <td><input type="text" class="form-control item-desc" required placeholder="Service / Item" /></td>
    <td><input type="number" step="0.01" min="0.01" class="form-control item-qty" value="1" /></td>
    <td><input type="number" step="0.01" min="0" class="form-control item-price" value="0" /></td>
    <td><input type="number" step="0.01" min="0" class="form-control item-tax" value="18" /></td>
    <td><button type="button" class="btn btn-danger btn-sm" onclick="this.closest('tr').remove()">✕</button></td>
  `;
  tbody.appendChild(tr);
}

function onSelectGenericProductRow(selectEl) {
  const pid = Number(selectEl.value);
  const tr = selectEl.closest("tr");
  const prod = cachedProducts.find((p) => p.id === pid);
  if (prod) {
    tr.querySelector(".item-desc").value = prod.name;
    tr.querySelector(".item-price").value = prod.unit_price;
    tr.querySelector(".item-tax").value = prod.tax_rate;
  }
}

function _collectItemsFromBody(tbodyId) {
  const items = [];
  document.querySelectorAll(`#${tbodyId} tr`).forEach((tr) => {
    const desc = tr.querySelector(".item-desc").value.trim();
    if (!desc) return;
    items.push({
      product_id: tr.querySelector(".item-prod").value || null,
      description: desc,
      quantity: Number(tr.querySelector(".item-qty").value) || 1,
      unit_price: Number(tr.querySelector(".item-price").value) || 0,
      tax_rate: Number(tr.querySelector(".item-tax").value) || 0,
    });
  });
  return items;
}

// -------------------- Quotes / Estimates --------------------

async function loadQuotes() {
  const search = encodeURIComponent(document.getElementById("quoteSearch").value || "");
  const status = encodeURIComponent(document.getElementById("quoteStatusFilter").value || "");
  const data = await api(`/api/quotes?search=${search}&status=${status}`);
  const list = data.quotes || [];
  const body = document.getElementById("quotesTableBody");
  body.innerHTML = list.length
    ? list
        .map(
          (q) => `
        <tr>
          <td style="white-space:nowrap;"><strong>${q.quote_number}</strong></td>
          <td>${q.customer_business || q.customer_name}</td>
          <td style="white-space:nowrap;">${q.quote_date}</td>
          <td style="white-space:nowrap;">${q.expiry_date}</td>
          <td style="white-space:nowrap;"><strong>${fmtMoney(q.total_amount)}</strong></td>
          <td style="white-space:nowrap;">${statusBadge(q.status)}</td>
          <td class="actions-cell">
            <a class="btn btn-navy btn-sm" href="/api/quotes/${q.id}/pdf" target="_blank">PDF</a>
            ${q.status !== "Invoiced"
              ? `<button class="btn btn-primary btn-sm" onclick="convertQuote(${q.id})">Convert to Invoice</button>`
              : `<button class="btn btn-primary btn-sm" tabindex="-1" aria-hidden="true" style="visibility:hidden; pointer-events:none;">Convert to Invoice</button>`}
            <button class="btn btn-danger btn-sm" onclick="deleteQuote(${q.id})">Del</button>
          </td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="empty-state">No quotes yet. Click "+ New Quote" to create one.</td></tr>`;
}

async function openQuoteModal() {
  await _ensureCustomersAndProducts();
  if (cachedCustomers.length === 0) {
    showToast("Please add a customer first.");
    return;
  }
  document.getElementById("qCustomer").innerHTML = cachedCustomers
    .map((c) => `<option value="${c.id}">${c.business_name || c.name}</option>`)
    .join("");
  const nextQ = await api("/api/quotes/next-number");
  document.getElementById("qNumber").value = nextQ.quote_number;
  const today = new Date();
  const exp = new Date(today.getTime() + 30 * 86400000);
  document.getElementById("qDate").value = today.toISOString().slice(0, 10);
  document.getElementById("qExpiry").value = exp.toISOString().slice(0, 10);
  document.getElementById("quoteItemsBody").innerHTML = "";
  addGenericItemRow("quoteItemsBody");
  openModal("quoteModal");
}

async function saveQuote(e) {
  e.preventDefault();
  const items = _collectItemsFromBody("quoteItemsBody");
  if (!items.length) return showToast("Add at least one item.");
  const payload = {
    customer_id: Number(document.getElementById("qCustomer").value),
    quote_number: document.getElementById("qNumber").value,
    quote_date: document.getElementById("qDate").value,
    expiry_date: document.getElementById("qExpiry").value,
    status: document.getElementById("qStatus").value,
    discount_amount: Number(document.getElementById("qDiscount").value) || 0,
    notes: document.getElementById("qNotes").value,
    items,
  };
  await api("/api/quotes", { method: "POST", body: JSON.stringify(payload) });
  showToast("Quote created.");
  closeModal("quoteModal");
  loadQuotes();
}

async function convertQuote(id) {
  try {
    const res = await api(`/api/quotes/${id}/convert`, { method: "POST" });
    showToast(res.message || "Converted to invoice!");
    loadQuotes();
    loadInvoices();
    loadDashboard();
  } catch (err) {
    showToast(err.message || "Failed to convert quote.");
  }
}

async function deleteQuote(id) {
  if (!confirm("Delete this quote?")) return;
  await api(`/api/quotes/${id}`, { method: "DELETE" });
  showToast("Quote deleted.");
  loadQuotes();
}

// -------------------- Recurring Invoices --------------------

async function loadRecurring() {
  const data = await api("/api/recurring");
  const list = data.recurring || [];
  const body = document.getElementById("recurringTableBody");
  body.innerHTML = list.length
    ? list
        .map(
          (r) => `
        <tr>
          <td><strong>${r.profile_name}</strong></td>
          <td>${r.customer_business || r.customer_name}</td>
          <td>${r.frequency}</td>
          <td>${r.next_invoice_date}</td>
          <td><strong>${fmtMoney(r.total_amount)}</strong></td>
          <td>${statusBadge(r.status)}</td>
          <td class="actions-cell">
            <button class="btn btn-primary btn-sm" onclick="generateRecurringNow(${r.id})">Generate Now</button>
            <button class="btn btn-outline btn-sm" onclick="toggleRecurring(${r.id})">${r.status === "Active" ? "Pause" : "Resume"}</button>
            <button class="btn btn-danger btn-sm" onclick="deleteRecurring(${r.id})">Del</button>
          </td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="empty-state">No recurring profiles yet.</td></tr>`;
}

async function openRecurringModal() {
  await _ensureCustomersAndProducts();
  if (cachedCustomers.length === 0) return showToast("Please add a customer first.");
  document.getElementById("recCustomer").innerHTML = cachedCustomers
    .map((c) => `<option value="${c.id}">${c.business_name || c.name}</option>`)
    .join("");
  document.getElementById("recProfileName").value = "";
  document.getElementById("recStartDate").value = new Date().toISOString().slice(0, 10);
  document.getElementById("recItemsBody").innerHTML = "";
  addGenericItemRow("recItemsBody");
  openModal("recurringModal");
}

async function saveRecurring(e) {
  e.preventDefault();
  const items = _collectItemsFromBody("recItemsBody");
  if (!items.length) return showToast("Add at least one item.");
  const payload = {
    profile_name: document.getElementById("recProfileName").value,
    customer_id: Number(document.getElementById("recCustomer").value),
    frequency: document.getElementById("recFrequency").value,
    start_date: document.getElementById("recStartDate").value,
    notes: document.getElementById("recNotes").value,
    items,
  };
  await api("/api/recurring", { method: "POST", body: JSON.stringify(payload) });
  showToast("Recurring profile created.");
  closeModal("recurringModal");
  loadRecurring();
}

async function generateRecurringNow(id) {
  try {
    const res = await api(`/api/recurring/${id}/generate`, { method: "POST" });
    showToast(res.message || "Invoice generated!");
    loadRecurring();
    loadInvoices();
    loadDashboard();
  } catch (err) {
    showToast(err.message || "Failed to generate invoice.");
  }
}

async function toggleRecurring(id) {
  await api(`/api/recurring/${id}/toggle`, { method: "PATCH" });
  showToast("Recurring status updated.");
  loadRecurring();
}

async function deleteRecurring(id) {
  if (!confirm("Delete this recurring profile?")) return;
  await api(`/api/recurring/${id}`, { method: "DELETE" });
  showToast("Profile deleted.");
  loadRecurring();
}

// -------------------- Expenses --------------------

async function loadExpenses() {
  const search = encodeURIComponent(document.getElementById("expSearch").value || "");
  const cat = encodeURIComponent(document.getElementById("expCatFilter").value || "");
  const data = await api(`/api/expenses?search=${search}&category=${cat}`);
  const list = data.expenses || [];
  const body = document.getElementById("expensesTableBody");
  body.innerHTML = list.length
    ? list
        .map(
          (e) => `
        <tr>
          <td>${e.expense_date}</td>
          <td><strong>${e.category}</strong></td>
          <td>${e.vendor_name || "—"}</td>
          <td>${e.customer_business || e.customer_name || "—"}</td>
          <td>${e.payment_method}</td>
          <td style="color: var(--danger); font-weight:600;">${fmtMoney(e.amount)}</td>
          <td><button class="btn btn-danger btn-sm" onclick="deleteExpense(${e.id})">Del</button></td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="7" class="empty-state">No expenses recorded yet.</td></tr>`;
}

async function openExpenseModal() {
  await _ensureCustomersAndProducts();
  document.getElementById("expCustomer").innerHTML =
    `<option value="">-- Non-billable / Internal --</option>` +
    cachedCustomers.map((c) => `<option value="${c.id}">${c.business_name || c.name}</option>`).join("");
  document.getElementById("expDate").value = new Date().toISOString().slice(0, 10);
  document.getElementById("expVendor").value = "";
  document.getElementById("expAmount").value = "";
  document.getElementById("expTax").value = "0";
  document.getElementById("expRef").value = "";
  document.getElementById("expNotes").value = "";
  openModal("expenseModal");
}

async function saveExpense(e) {
  e.preventDefault();
  const custVal = document.getElementById("expCustomer").value;
  const payload = {
    expense_date: document.getElementById("expDate").value,
    category: document.getElementById("expCategory").value,
    vendor_name: document.getElementById("expVendor").value,
    amount: Number(document.getElementById("expAmount").value),
    tax_amount: Number(document.getElementById("expTax").value) || 0,
    payment_method: document.getElementById("expMethod").value,
    customer_id: custVal ? Number(custVal) : null,
    is_billable: Boolean(custVal),
    reference_number: document.getElementById("expRef").value,
    notes: document.getElementById("expNotes").value,
  };
  await api("/api/expenses", { method: "POST", body: JSON.stringify(payload) });
  showToast("Expense recorded.");
  closeModal("expenseModal");
  loadExpenses();
}

async function deleteExpense(id) {
  if (!confirm("Delete this expense?")) return;
  await api(`/api/expenses/${id}`, { method: "DELETE" });
  showToast("Expense deleted.");
  loadExpenses();
}

// -------------------- Time Tracking --------------------

async function loadTimeLogs() {
  const status = encodeURIComponent(document.getElementById("timeStatusFilter").value || "");
  const data = await api(`/api/time-logs?status=${status}`);
  const list = data.time_logs || [];
  const body = document.getElementById("timeLogsTableBody");
  body.innerHTML = list.length
    ? list
        .map(
          (t) => `
        <tr>
          <td>${t.status === "Unbilled" ? `<input type="checkbox" class="time-chk" value="${t.id}" />` : ""}</td>
          <td>${t.log_date}</td>
          <td>${t.customer_business || t.customer_name}</td>
          <td><strong>${t.project_name}</strong><div style="font-size:0.8rem; color:var(--text-muted);">${t.task_name}</div></td>
          <td>${Number(t.hours)}h</td>
          <td>${fmtMoney(t.hourly_rate)}</td>
          <td><strong>${fmtMoney(Number(t.hours) * Number(t.hourly_rate))}</strong></td>
          <td>${statusBadge(t.status === "Billed" ? "Paid" : "Sent").replace(/>(Paid|Sent)</, `>${t.status}<`)}</td>
          <td><button class="btn btn-danger btn-sm" onclick="deleteTimeLog(${t.id})">Del</button></td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="9" class="empty-state">No time logs recorded yet.</td></tr>`;
}

function toggleAllTimeLogs(master) {
  document.querySelectorAll(".time-chk").forEach((c) => (c.checked = master.checked));
}

async function openTimeModal() {
  await _ensureCustomersAndProducts();
  if (cachedCustomers.length === 0) return showToast("Please add a customer first.");
  document.getElementById("timeCustomer").innerHTML = cachedCustomers
    .map((c) => `<option value="${c.id}">${c.business_name || c.name}</option>`)
    .join("");
  document.getElementById("timeDate").value = new Date().toISOString().slice(0, 10);
  openModal("timeModal");
}

async function saveTimeLog(e) {
  e.preventDefault();
  const payload = {
    customer_id: Number(document.getElementById("timeCustomer").value),
    log_date: document.getElementById("timeDate").value,
    project_name: document.getElementById("timeProject").value,
    task_name: document.getElementById("timeTask").value,
    hours: Number(document.getElementById("timeHours").value),
    hourly_rate: Number(document.getElementById("timeRate").value),
    notes: document.getElementById("timeNotes").value,
  };
  await api("/api/time-logs", { method: "POST", body: JSON.stringify(payload) });
  showToast("Time log saved.");
  closeModal("timeModal");
  loadTimeLogs();
}

async function invoiceSelectedTimeLogs() {
  const ids = Array.from(document.querySelectorAll(".time-chk:checked")).map((c) => Number(c.value));
  if (!ids.length) return showToast("Select at least one unbilled time log.");
  try {
    const res = await api("/api/time-logs/invoice", { method: "POST", body: JSON.stringify({ time_log_ids: ids }) });
    showToast(res.message || "Invoice created from timesheet!");
    loadTimeLogs();
  } catch (err) {
    showToast(err.message);
  }
}

async function deleteTimeLog(id) {
  if (!confirm("Delete this time log?")) return;
  await api(`/api/time-logs/${id}`, { method: "DELETE" });
  showToast("Time log deleted.");
  loadTimeLogs();
}

// -------------------- Reports & Analytics --------------------

async function loadReports() {
  const data = await api("/api/reports");
  const rev = data.revenue || {};
  const exp = data.expenses || {};
  const netProfit = Number(rev.total_collected || 0) - Number(exp.total_expenses || 0);

  document.getElementById("reportKpis").innerHTML = `
    <div class="kpi-card"><div class="kpi-label">Total Invoiced</div><div class="kpi-value">${fmtMoney(rev.total_invoiced)}</div><div class="kpi-sub">Excluding Drafts</div></div>
    <div class="kpi-card"><div class="kpi-label">Payments Collected</div><div class="kpi-value" style="color:var(--success);">${fmtMoney(rev.total_collected)}</div><div class="kpi-sub">GST Billed: ${fmtMoney(rev.total_tax_billed)}</div></div>
    <div class="kpi-card"><div class="kpi-label">Total Expenses</div><div class="kpi-value" style="color:var(--danger);">${fmtMoney(exp.total_expenses)}</div><div class="kpi-sub">Input Tax: ${fmtMoney(exp.total_expense_tax)}</div></div>
    <div class="kpi-card"><div class="kpi-label">Net Cash Flow</div><div class="kpi-value" style="color:${netProfit >= 0 ? "var(--success)" : "var(--danger)"};">${fmtMoney(netProfit)}</div><div class="kpi-sub">Collected − Expenses</div></div>
  `;

  const custs = data.customer_summary || [];
  document.getElementById("repCustomerBody").innerHTML = custs.length
    ? custs
        .map(
          (c) => `<tr><td><strong>${c.business_name || c.name}</strong></td><td>${c.invoice_count}</td><td>${fmtMoney(c.billed)}</td><td>${fmtMoney(c.paid)}</td><td><strong>${fmtMoney(c.outstanding)}</strong></td></tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="empty-state">No data yet.</td></tr>`;

  const cats = data.expense_by_category || [];
  document.getElementById("repExpenseBody").innerHTML = cats.length
    ? cats.map((e) => `<tr><td><strong>${e.category}</strong></td><td>${e.count}</td><td>${fmtMoney(e.total)}</td></tr>`).join("")
    : `<tr><td colspan="3" class="empty-state">No expenses yet.</td></tr>`;

  const taxRows = data.tax_summary || [];
  document.getElementById("repTaxBody").innerHTML = taxRows.length
    ? taxRows
        .map(
          (t) => `
        <tr>
          <td><strong>${t.month_label}</strong></td>
          <td>${t.invoice_count}</td>
          <td>${fmtMoney(t.taxable_amount)}</td>
          <td>${fmtMoney(t.cgst)}</td>
          <td>${fmtMoney(t.sgst)}</td>
          <td><strong>${fmtMoney(t.output_gst)}</strong></td>
          <td>${fmtMoney(t.input_gst)}</td>
          <td><strong style="color:${Number(t.net_gst) >= 0 ? "var(--primary-accent)" : "var(--success)"};">${fmtMoney(t.net_gst)}</strong></td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="8" class="empty-state">No tax records yet.</td></tr>`;
}

async function openShareInvoice(id, invNumber) {
  try {
    const res = await api(`/api/invoices/${id}/share`, { method: "POST" });
    document.getElementById("shareModalTitle").textContent = `Share Invoice ${invNumber}`;
    document.getElementById("shareInvId").value = id;
    document.getElementById("shareUrlInput").value = res.share_url;
    document.getElementById("shareEmailInput").value = res.customer_email || "";
    document.getElementById("shareWhatsappBtn").href = res.whatsapp_url;
    document.getElementById("shareOpenLinkBtn").href = res.share_url;
    openModal("shareInvoiceModal");
  } catch (err) {
    showToast(err.message);
  }
}

function copyShareUrl() {
  const input = document.getElementById("shareUrlInput");
  input.select();
  navigator.clipboard?.writeText(input.value);
  showToast("Public invoice link copied!");
}

async function sendInvoiceEmail() {
  const id = document.getElementById("shareInvId").value;
  const to_email = document.getElementById("shareEmailInput").value;
  try {
    const res = await api(`/api/invoices/${id}/send-email`, {
      method: "POST",
      body: JSON.stringify({ to_email }),
    });
    showToast(res.message);
    if (res.mode === "mailto" && res.mailto_url) {
      window.location.href = res.mailto_url;
    }
  } catch (err) {
    showToast(err.message);
  }
}

// -------------------- Init --------------------

(async function init() {
  try {
    const [me, dash] = await Promise.all([api("/api/auth/me"), api("/api/dashboard")]);
    currentUser = me.user;
    document.getElementById("userBizLabel").textContent = currentUser.business_name || currentUser.full_name;
    renderDashboard(dash);
  } catch (err) {
    window.location.href = "/";
  }
})();

// -------------------- Proof of Work & Negotiation Room --------------------

async function openCollabModal(invId, invNumber) {
  document.getElementById("collabInvId").value = invId;
  document.getElementById("collabModalTitle").textContent = `Proof & Negotiation — ${invNumber}`;
  document.getElementById("proofDate").value = new Date().toISOString().slice(0, 10);
  openModal("collabModal");
  await refreshCollabModal(invId);
}

async function refreshCollabModal(invId) {
  const d = await api(`/api/invoices/${invId}/collaboration`);
  const inv = d.invoice;
  document.getElementById("collabSummaryBar").innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; background:var(--bg); border:1px solid var(--border); padding:10px 12px; border-radius:var(--radius-sm); font-size:0.86rem;">
      <div><strong>${inv.invoice_number}</strong> • Due: <strong>${inv.due_date}</strong> • Total: <strong>${fmtMoney(inv.total_amount)}</strong></div>
      <a href="${d.share_url}" target="_blank" class="btn btn-navy btn-sm">Open Client Collaboration Link</a>
    </div>
  `;

  const proofsEl = document.getElementById("collabProofsList");
  const proofs = d.proofs || [];
  proofsEl.innerHTML = proofs.length
    ? proofs
        .map(
          (p) => `
        <div style="border:1px solid var(--border); border-radius:8px; padding:10px; background:#fff; font-size:0.85rem;">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px;">
            <strong>${p.title}</strong>
            ${p.customer_verified ? `<span class="badge badge-paid">Verified (${p.verified_by || "Client"})</span>` : `<span class="badge badge-draft">Awaiting Sign-off</span>`}
          </div>
          <div style="color:var(--text-muted); font-size:0.78rem; margin-top:2px;">${p.completed_by || "Team"} ${p.completion_date ? "• " + p.completion_date : ""}</div>
          ${p.notes ? `<div style="margin-top:4px;">${p.notes}</div>` : ""}
          <div style="display:flex; gap:8px; margin-top:6px;">
            ${p.proof_url ? `<a href="${p.proof_url}" target="_blank" class="btn btn-outline btn-sm">View Link</a>` : ""}
            <button class="btn btn-danger btn-sm" onclick="deleteInvoiceProof(${invId}, ${p.id})">Remove</button>
          </div>
        </div>`
        )
        .join("")
    : `<div class="empty-state">No proof of work attached yet.</div>`;

  const negEl = document.getElementById("collabNegotiationsList");
  const negs = d.negotiations || [];
  negEl.innerHTML = negs.length
    ? negs
        .map(
          (n) => `
        <div style="border:1px solid var(--border); border-radius:8px; padding:10px; background:#fff; font-size:0.85rem;">
          <div style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-bottom:4px;">
            <strong style="color:#EA580C;">${n.proposal_type}</strong>
            ${statusBadge(n.status === "Accepted" ? "Paid" : n.status === "Rejected" ? "Overdue" : "Sent")}
          </div>
          <div>${n.message}</div>
          ${(n.proposed_due_date || n.proposed_amount) ? `<div style="font-size:0.78rem; color:var(--text-muted); margin-top:3px;">${n.proposed_due_date ? "Proposed Due: " + n.proposed_due_date + " " : ""}${n.proposed_amount ? "• Amount: " + fmtMoney(n.proposed_amount) : ""}</div>` : ""}
          ${n.status === "Pending"
            ? `<div style="display:flex; gap:6px; margin-top:8px;">
                <button class="btn btn-primary btn-sm" onclick="respondNegotiation(${invId}, ${n.id}, 'Accepted')">Accept</button>
                <button class="btn btn-danger btn-sm" onclick="respondNegotiation(${invId}, ${n.id}, 'Rejected')">Reject</button>
              </div>`
            : n.owner_reply
              ? `<div style="margin-top:6px; font-size:0.8rem; color:var(--text-muted);">Reply: ${n.owner_reply}</div>`
              : ""}
        </div>`
        )
        .join("")
    : `<div class="empty-state">No client negotiation requests yet.</div>`;
}

async function addInvoiceProof(e) {
  e.preventDefault();
  const invId = document.getElementById("collabInvId").value;
  await api(`/api/invoices/${invId}/proofs`, {
    method: "POST",
    body: JSON.stringify({
      title: document.getElementById("proofTitle").value,
      completed_by: document.getElementById("proofBy").value,
      completion_date: document.getElementById("proofDate").value,
      proof_url: document.getElementById("proofUrl").value,
      notes: document.getElementById("proofNotes").value,
    }),
  });
  document.getElementById("proofTitle").value = "";
  document.getElementById("proofUrl").value = "";
  document.getElementById("proofNotes").value = "";
  showToast("Proof of work attached.");
  await refreshCollabModal(invId);
}

async function deleteInvoiceProof(invId, pid) {
  await api(`/api/invoices/${invId}/proofs/${pid}`, { method: "DELETE" });
  showToast("Proof removed.");
  await refreshCollabModal(invId);
}

async function respondNegotiation(invId, nid, decision) {
  const reply = prompt(`Optional reply to client (${decision}):`, decision === "Accepted" ? "Approved! Updated invoice schedule." : "Unable to approve this request.");
  if (reply === null) return;
  await api(`/api/invoices/${invId}/negotiations/${nid}/respond`, {
    method: "POST",
    body: JSON.stringify({ status: decision, owner_reply: reply }),
  });
  showToast(`Proposal ${decision.toLowerCase()}.`);
  await refreshCollabModal(invId);
  loadInvoices();
  loadDashboard();
}
