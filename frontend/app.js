const API = ""; // relative API: same backend that serves this frontend
    let limit = 10;
    let offset = 0;
    let total = 0;
    let analysisInProgress = false;
    // Tokens live only in memory; do not persist them in localStorage.
    let authToken = null;
    let currentUserId = null;
    let currentRole = null;
    let staffMutationInProgress = false;
    let pendingInviteToken = null;
    let deletionInProgress = false;
    let historyRequestSequence = 0;
    let latestAnalysisId = null;
    // A reused bearer token still cannot revive a previous UI session.
    let sessionGeneration = 0;
    let loginRequestSequence = 0;

    function isCurrentSession(token, generation) {
      return Boolean(token) && authToken === token && sessionGeneration === generation;
    }

    function logout() {
      ++sessionGeneration; // Invalidate all in-flight UI work.
      ++loginRequestSequence;
      ++historyRequestSequence; // Invalidate pending history responses.
      latestAnalysisId = null;
      authToken = null;
      currentUserId = null;
      currentRole = null;
      analysisInProgress = false;
      staffMutationInProgress = false;
      deletionInProgress = false;
      pendingInviteToken = null;
      $("btnLogin").disabled = false;
      $("btnAnalyze").disabled = false;
      $("btnAddStaff").disabled = false;
      $("btnChangePassword").disabled = false;
      $("analysisCard").setAttribute("aria-busy", "false");
      $("staffPanel").hidden = true;
      $("staffBody").innerHTML = "";
      $("staffInviteLink").value = "";
      $("staffInviteLinkPanel").hidden = true;
      $("currentPassword").value = "";
      $("newPassword").value = "";
      $("newPasswordRepeat").value = "";
      $("staffError").textContent = "";
      $("staffSuccess").textContent = "";
      $("workspace").hidden = true;
      $("loginPanel").hidden = false;
      $("loginPassword").value = "";
      $("historyBody").innerHTML = "";
      $("historyError").textContent = "";
      $("historySuccess").textContent = "";
      $("analysisCard").innerHTML = "";
      $("sessionInfo").textContent = "";
      closeModal();
    }

    async function apiFetch(path, options = {}) {
      const requestToken = authToken;
      const requestGeneration = sessionGeneration;
      if (!requestToken) throw new Error("Inicia sesión para continuar.");
      const res = await fetch(API + path, {
        ...options,
        headers: { ...(options.headers || {}), Authorization: "Bearer " + requestToken }
      });
      if (res.status === 401) {
        // A delayed 401 from user A must not log out user B.
        if (isCurrentSession(requestToken, requestGeneration)) logout();
        throw new Error("La sesión ha caducado. Vuelve a iniciar sesión.");
      }
      return res;
    }

    async function login(event) {
      event.preventDefault();
      const attempt = ++loginRequestSequence;
      const startingGeneration = sessionGeneration;
      const btn = $("btnLogin");
      btn.disabled = true;
      $("loginError").textContent = "";
      try {
        const response = await fetch(API + "/auth/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            organization: $("loginOrg").value.trim(),
            email: $("loginEmail").value.trim(),
            password: $("loginPassword").value,
          })
        });
        if (response.status === 429) {
          throw new Error("Demasiados intentos de acceso. Vuelve a probar en 15 minutos.");
        }
        if (!response.ok) throw new Error("No se pudo iniciar sesión. Comprueba tus credenciales.");
        const data = await response.json();
        if (attempt !== loginRequestSequence || startingGeneration !== sessionGeneration) return;
        if (!data.access_token) throw new Error("El servidor no devolvió una sesión válida.");
        ++sessionGeneration;
        authToken = data.access_token;
        currentUserId = data.user_id ?? null;
        currentRole = data.role ?? null;
        $("loginPassword").value = "";
        $("loginPanel").hidden = true;
        $("workspace").hidden = false;
        $("sessionInfo").textContent = "Gestoría: " + $("loginOrg").value.trim();
        const mayManage = currentRole === "owner" || currentRole === "admin";
        $("staffPanel").hidden = !mayManage;
        $("staffRoleAdmin").hidden = currentRole !== "owner";
        if (currentRole !== "owner") $("staffRole").value = "employee";
        const newToken = authToken, newGeneration = sessionGeneration;
        await loadAnalyses(true);
        if (mayManage && isCurrentSession(newToken, newGeneration)) await loadStaff();
      } catch (error) {
        if (attempt === loginRequestSequence) {
          $("loginError").textContent = error.message || "No se pudo iniciar sesión.";
        }
      } finally {
        if (attempt === loginRequestSequence) btn.disabled = false;
      }
    }

    const $ = (id) => document.getElementById(id);


    function clearStaffNotices() {
      $("staffError").textContent = "";
      $("staffSuccess").textContent = "";
    }

    function staffResponseMessage(status) {
      if (status === 403) return "No tienes permisos para gestionar esta cuenta.";
      if (status === 404) return "Ese empleado no pertenece a esta gestoría.";
      if (status === 409) return "No se puede crear la cuenta. Comprueba que el correo no esté registrado.";
      if (status === 422) return "Comprueba el correo, la contraseña y el rol elegido.";
      if (status >= 500) return "El servidor no ha podido completar la operación.";
      return "No se pudo completar la operación (HTTP " + status + ").";
    }

    async function loadStaff() {
      if (currentRole !== "owner" && currentRole !== "admin") return;
      const requestToken = authToken, requestGeneration = sessionGeneration;
      try {
        const response = await apiFetch("/staff");
        if (!response.ok) throw new Error(staffResponseMessage(response.status));
        const data = await response.json();
        // Prevent a late response from repopulating the DOM after logout.
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        const items = Array.isArray(data.items) ? data.items : [];
        $("staffBody").innerHTML = items.length ? items.map((person) => {
          const canDisable = person.is_active
            && Number(person.user_id) !== Number(currentUserId)
            && person.role !== "owner"
            && (currentRole === "owner" || person.role === "employee");
          return `<tr>
            <td>${escapeHtml(person.email)}</td>
            <td>${escapeHtml(person.role)}</td>
            <td>${person.is_active ? "Activo" : "Desactivado"}</td>
            <td>${canDisable
              ? `<button type="button" class="btn btn-ghost" data-disable-id="${escapeHtml(person.user_id)}">Desactivar</button>`
              : "—"}</td>
          </tr>`;
        }).join("") : '<tr><td colspan="4">No hay empleados.</td></tr>';
        document.querySelectorAll("#staffBody button[data-disable-id]").forEach((button) => {
          button.addEventListener("click", () => disableStaff(button.dataset.disableId));
        });
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          $("staffError").textContent = error.message || "No se pudo cargar el equipo.";
        }
      }
    }

    async function addStaff(event) {
      event.preventDefault();
      if (staffMutationInProgress || !authToken) return;
      const requestToken = authToken, requestGeneration = sessionGeneration;
      clearStaffNotices();
      staffMutationInProgress = true;
      $("btnAddStaff").disabled = true;
      try {
        const response = await apiFetch("/staff/invitations", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            email: $("staffEmail").value.trim(),
            role: $("staffRole").value,
          }),
        });
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (!response.ok) throw new Error(staffResponseMessage(response.status));
        const result = await response.json();
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        const slug = $("loginOrg").value.trim();
        const link = window.location.origin + "/#invite=" +
          encodeURIComponent(result.invite_token) + "&org=" + encodeURIComponent(slug);
        $("staffInviteLink").value = link;
        $("staffInviteLinkPanel").hidden = false;
        $("staffEmail").value = "";
        $("staffSuccess").textContent = result.email_verification_required
          ? "Invitación creada. Código enviado al destinatario. Comparte el enlace por un canal independiente."
          : "Invitación creada. Envía el enlace de forma privada; caduca en 24 horas.";
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          $("staffError").textContent = error.message || "No se pudo añadir el empleado.";
        }
      } finally {
        if (isCurrentSession(requestToken, requestGeneration)) {
          staffMutationInProgress = false;
          $("btnAddStaff").disabled = false;
        }
      }
    }

    async function disableStaff(userId) {
      if (staffMutationInProgress || !authToken) return;
      if (!confirm("¿Desactivar el acceso de este empleado?")) return;
      const requestToken = authToken, requestGeneration = sessionGeneration;
      clearStaffNotices();
      staffMutationInProgress = true;
      try {
        const response = await apiFetch("/staff/" + encodeURIComponent(userId) + "/disable", {
          method: "POST",
        });
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (!response.ok) throw new Error(staffResponseMessage(response.status));
        $("staffSuccess").textContent = "Acceso desactivado.";
        await loadStaff();
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          $("staffError").textContent = error.message || "No se pudo desactivar.";
        }
      } finally {
        if (isCurrentSession(requestToken, requestGeneration)) {
          staffMutationInProgress = false;
        }
      }
    }

    function initializeInvite() {
      const fragment = window.location.hash || "";
      if (!fragment.startsWith("#invite=")) return;
      const params = new URLSearchParams(fragment.slice(1));
      const token = params.get("invite") || "";
      if (token.length < 20 || token.length > 200) return;
      pendingInviteToken = token;
      $("invitePanel").hidden = false;
      $("loginPanel").hidden = true;
      const org = params.get("org");
      if (org) $("loginOrg").value = org;
      // Avoid leaving the secret in browser history or accidental screenshots of URLs.
      if (window.history && window.history.replaceState) {
        window.history.replaceState(null, "", window.location.pathname || "/");
      }
    }

    async function acceptInvite(event) {
      event.preventDefault();
      if (!pendingInviteToken) return;
      $("inviteAcceptError").textContent = "";
      if ($("inviteNewPassword").value !== $("inviteConfirmPassword").value) {
        $("inviteAcceptError").textContent = "Las contraseñas no coinciden.";
        return;
      }
      const btn = $("btnAcceptInvite");
      const inviteSession = sessionGeneration, inviteToken = pendingInviteToken;
      btn.disabled = true;
      try {
        const response = await fetch(API + "/auth/invitations/accept", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            token: pendingInviteToken,
            password: $("inviteNewPassword").value,
            ...($("inviteEmailProof").value.trim() ? { email_proof: $("inviteEmailProof").value.trim() } : {}),
          }),
        });
        if (inviteSession !== sessionGeneration || pendingInviteToken !== inviteToken) return;
        if (!response.ok) throw new Error("Invitación inválida, caducada o ya utilizada.");
        pendingInviteToken = null;
        $("inviteEmailProof").value = "";
        $("inviteNewPassword").value = "";
        $("inviteConfirmPassword").value = "";
        $("invitePanel").hidden = true;
        $("loginPanel").hidden = false;
        $("loginError").textContent = "Cuenta activada. Accede con tu correo y nueva contraseña.";
      } catch (error) {
        if (inviteSession === sessionGeneration && pendingInviteToken === inviteToken) {
          $("inviteAcceptError").textContent = error.message || "No se pudo aceptar la invitación.";
        }
      } finally {
        btn.disabled = false;
      }
    }

    async function updatePassword(event) {
      event.preventDefault();
      const requestToken = authToken, requestGeneration = sessionGeneration;
      $("passwordError").textContent = "";
      if ($("newPassword").value !== $("newPasswordRepeat").value) {
        $("passwordError").textContent = "Las nuevas contraseñas no coinciden.";
        return;
      }
      const btn = $("btnChangePassword");
      btn.disabled = true;
      try {
        const response = await apiFetch("/auth/password", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            current_password: $("currentPassword").value,
            new_password: $("newPassword").value,
          }),
        });
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (!response.ok) {
          if (response.status === 400) throw new Error("Contraseña actual incorrecta o repetida.");
          throw new Error("No se pudo actualizar la contraseña.");
        }
        logout();
        $("loginError").textContent = "Contraseña cambiada. Inicia sesión de nuevo.";
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          $("passwordError").textContent = error.message || "Error al cambiar la contraseña.";
        }
      } finally {
        btn.disabled = false;
      }
    }

    function statusClass(status) {
      const s = (status || "").toUpperCase();
      if (s === "OK") return "ok";
      if (s === "REVISAR") return "warn";
      return "risk";
    }

    function statusBadge(status) {
      const cls = statusClass(status);
      return `<span class="badge ${cls}"><span class="dot"></span>${escapeHtml(status || "-")}</span>`;
    }

    function severityClass(severity) {
      const s = (severity || "").toLowerCase();
      if (s === "error") return "error";
      if (s === "warning") return "warning";
      return "info";
    }

    function scoreColor(score) {
      if (score >= 75) return "var(--ok)";
      if (score >= 55) return "var(--warn)";
      return "var(--risk)";
    }

    function clampScore(score) {
      return Math.max(0, Math.min(100, Number(score || 0)));
    }

    function escapeHtml(value) {
      return String(value ?? "")
        .replaceAll("&", "&amp;")
        .replaceAll("<", "&lt;")
        .replaceAll(">", "&gt;")
        .replaceAll('"', "&quot;")
        .replaceAll("'", "&#039;");
    }

    function formatDate(value) {
      return (value || "").replace("T", " ").slice(0, 19);
    }

    async function checkHealth() {
      try {
        const res = await fetch(API + "/health");
        if (!res.ok) throw new Error("offline");
        $("apiDot").classList.add("online");
        $("apiStatus").textContent = "API online · " + window.location.host;
      } catch {
        $("apiDot").classList.remove("online");
        $("apiStatus").textContent = "API offline · " + window.location.host;
      }
    }

    function buildQuery() {
      const params = new URLSearchParams();
      params.set("limit", limit);
      params.set("offset", offset);

      const filename = $("f_filename").value.trim();
      const minScore = $("f_minscore").value.trim();
      const status = $("f_status").value;

      if (filename) params.set("filename", filename);
      if (minScore !== "") params.set("min_score", minScore);
      if (status) params.set("status", status);

      return params.toString();
    }

    function renderError(targetId, title, message, error = null) {
      $(targetId).innerHTML = `
        <div class="error-box">
          <strong>${escapeHtml(title)}</strong>
          <div>${escapeHtml(message)}</div>
          ${error ? `<pre>${escapeHtml(error.message || error)}</pre>` : ""}
        </div>
      `;
    }

    function renderAnalysis(data) {
      latestAnalysisId = data.id ?? null;
      const score = clampScore(data.score);
      const color = scoreColor(score);
      const findings = data.findings || [];

      const findingsHtml = findings.length
        ? `<ul class="findings">
            ${findings.map((f) => `
              <li>
                <span class="severity ${severityClass(f.severity)}">[${escapeHtml((f.severity || "").toUpperCase())}]</span>
                ${escapeHtml(f.message || f.code || "")}
                ${f.hint ? `<div class="muted">${escapeHtml(f.hint)}</div>` : ""}
              </li>
            `).join("")}
          </ul>`
        : `<div class="empty-state"><strong>Sin hallazgos</strong>No se han detectado incidencias relevantes.</div>`;

      $("analysisCard").innerHTML = `
        <div class="result-card">
          <div class="result-top">
            <div>
              <div class="doc-title">${escapeHtml(data.filename || "Documento")}</div>
              <div class="doc-meta">
                <span class="kv">ID: ${escapeHtml(data.id ?? "-")}</span>
                <span class="kv">${escapeHtml(data.pages ?? "-")} pág.</span>
                <span class="kv">${escapeHtml(data.chars ?? "-")} chars</span>
                <span class="kv">${escapeHtml(data.document_type || "-")}</span>
                ${statusBadge(data.status)}
              </div>
            </div>
            <div class="score-ring" style="background: conic-gradient(${color} ${score * 3.6}deg, rgba(148, 163, 184, 0.16) 0deg)">
              <span>${score}</span>
            </div>
          </div>

          <div class="progress"><div style="width:${score}%; background:${color}"></div></div>
          <div class="summary"><strong>Resumen:</strong> ${escapeHtml(data.summary || "Sin resumen disponible.")}</div>

          <h3 style="margin:18px 0 0;">Validaciones detectadas</h3>
          ${findingsHtml}
        </div>
      `;
    }

    async function uploadErrorMessage(response) {
      if (response.status >= 500) {
        return "El servidor no ha podido completar el análisis. Inténtalo de nuevo más tarde.";
      }
      try {
        const body = await response.json();
        if (typeof body.detail === "string") return body.detail;
      } catch {}
      return "No se pudo analizar el archivo (HTTP " + response.status + ").";
    }

    async function analyze() {
      if (analysisInProgress) return;
      const requestToken = authToken, requestGeneration = sessionGeneration;
      const fileInput = $("file");
      if (!fileInput.files.length) {
        alert("Selecciona un PDF");
        return;
      }

      analysisInProgress = true;
      $("btnAnalyze").disabled = true;
      $("analysisCard").setAttribute("aria-busy", "true");

      $("analysisCard").innerHTML = `
        <div class="empty-state loading">
          <strong>Analizando PDF...</strong>
          Extrayendo texto, aplicando reglas y guardando el informe en PostgreSQL.
        </div>
      `;

      try {
        const form = new FormData();
        form.append("file", fileInput.files[0]);

        const res = await apiFetch("/analyze", { method: "POST", body: form });
        if (requestToken && !isCurrentSession(requestToken, requestGeneration)) return;
        if (!res.ok) {
          throw new Error(await uploadErrorMessage(res));
        }

        const data = await res.json();
        if (requestToken && !isCurrentSession(requestToken, requestGeneration)) return;
        renderAnalysis(data);
        offset = 0;
        await loadAnalyses(false);
      } catch (error) {
        if (!requestToken || isCurrentSession(requestToken, requestGeneration)) {
          const message = error instanceof TypeError
            ? "No se pudo conectar con el servidor. Comprueba la conexión e inténtalo de nuevo."
            : error.message;
          renderError("analysisCard", "Error al analizar el PDF", message);
        }
      } finally {
        if (sessionGeneration === requestGeneration) {
          analysisInProgress = false;
          $("btnAnalyze").disabled = false;
          $("analysisCard").setAttribute("aria-busy", "false");
        }
      }
    }

    async function loadAnalyses(resetOffset = false) {
      if (resetOffset) offset = 0;
      const requestToken = authToken;
      const requestGeneration = sessionGeneration;
      const requestSequence = ++historyRequestSequence;

      try {
        const res = await apiFetch("/analyses?" + buildQuery());
        if (!res.ok) {
          const errorText = await res.text();
          throw new Error(`HTTP ${res.status}: ${errorText}`);
        }

        const data = await res.json();
        // Responses from before logout or a more recent refresh are stale.
        if (!isCurrentSession(requestToken, requestGeneration) ||
            requestSequence !== historyRequestSequence) return false;
        total = Number(data.total || 0);
        const items = data.items || [];

        $("historyBody").innerHTML = items.length
          ? items.map((a) => `
              <tr data-id="${escapeHtml(a.id)}">
                <td>${escapeHtml(a.id)}</td>
                <td>${escapeHtml(formatDate(a.created_at))}</td>
                <td>${escapeHtml(a.filename)}</td>
                <td>${statusBadge(a.status)}</td>
                <td class="right"><strong>${escapeHtml(a.score ?? "")}</strong></td>
                <td class="right">
                  <span class="history-actions">
                    <button class="export-link" type="button" data-export-id="${escapeHtml(a.id)}">JSON</button>
                    ${(currentRole === "owner" || currentRole === "admin")
                      ? `<button class="delete-link" type="button" data-delete-id="${escapeHtml(a.id)}" data-delete-filename="${escapeHtml(a.filename)}" aria-label="Eliminar informe ${escapeHtml(a.filename)}">Eliminar</button>`
                      : ""}
                  </span>
                </td>
              </tr>
            `).join("")
          : `<tr><td colspan="6" class="muted">No hay resultados.</td></tr>`;

        document.querySelectorAll("#historyBody button[data-export-id]").forEach((button) => {
          button.addEventListener("click", (event) => {
            event.stopPropagation();
            downloadExport(button.dataset.exportId);
          });
        });
        document.querySelectorAll("#historyBody button[data-delete-id]").forEach((button) => {
          button.addEventListener("click", (event) => {
            event.stopPropagation();
            deleteAnalysis(button.dataset.deleteId, button.dataset.deleteFilename, button);
          });
        });
        document.querySelectorAll("#historyBody tr[data-id]").forEach((row) => {
          row.addEventListener("click", () => openDetail(row.dataset.id));
        });

        const from = total === 0 ? 0 : offset + 1;
        const to = Math.min(offset + limit, total);
        $("pageInfo").textContent = `Mostrando ${from}-${to} de ${total}`;
        return true;
      } catch (error) {
        if (!isCurrentSession(requestToken, requestGeneration) ||
            requestSequence !== historyRequestSequence) return false;
        $("historyBody").innerHTML = `
          <tr>
            <td colspan="6">
              <div class="error-box">
                <strong>No se pudo cargar el historial</strong>
                <div>Comprueba que la API esté disponible en ${API}</div>
              </div>
            </td>
          </tr>
        `;
        return false;
      }
    }

    async function deleteAnalysis(id, filename, button = null) {
      if (!authToken || deletionInProgress ||
          (currentRole !== "owner" && currentRole !== "admin")) return;
      const numericId = Number(id);
      if (!Number.isSafeInteger(numericId) || numericId <= 0) return;
      const label = String(filename || "este informe");
      if (!confirm(`¿Eliminar definitivamente "${label}"? Esta acción no se puede deshacer.`)) return;

      const requestToken = authToken;
      const requestGeneration = sessionGeneration;
      deletionInProgress = true;
      if (button) button.disabled = true;
      $("historyError").textContent = "";
      $("historySuccess").textContent = "";
      try {
        const response = await apiFetch("/analyses/" + encodeURIComponent(numericId), {
          method: "DELETE"
        });
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (response.status !== 204) {
          if (response.status === 403) throw new Error("No tienes permisos para eliminar informes.");
          if (response.status === 404) throw new Error("El informe ya no existe o no pertenece a esta gestoría.");
          throw new Error("No se pudo eliminar el informe. Inténtalo de nuevo.");
        }

        if (Number(latestAnalysisId) === numericId && latestAnalysisId !== null) {
          latestAnalysisId = null;
          $("analysisCard").innerHTML = '<div class="empty-state"><strong>Informe eliminado</strong>El informe ya no figura en el historial.</div>';
        }
        closeModal();
        if (offset > 0 && total <= offset + 1) {
          offset = Math.max(0, offset - limit);
        }
        const refreshed = await loadAnalyses(false);
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        $("historySuccess").textContent = refreshed
          ? "Informe eliminado de la gestoría. Las exportaciones y copias de seguridad no se eliminan."
          : "Informe eliminado, pero no se pudo actualizar el historial. Pulsa Actualizar.";
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          $("historyError").textContent = error.message || "No se pudo eliminar el informe.";
        }
      } finally {
        if (isCurrentSession(requestToken, requestGeneration)) {
          deletionInProgress = false;
          if (button) button.disabled = false;
        }
      }
    }

    async function openDetail(id) {
      const requestToken = authToken, requestGeneration = sessionGeneration;
      try {
        const res = await apiFetch("/analyses/" + encodeURIComponent(id));
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        const score = clampScore(data.score);
        const color = scoreColor(score);
        const findings = data.findings || [];

        $("modalTitle").textContent = `Análisis #${data.id}`;
        $("modalSubtitle").textContent = data.filename || "";
        $("modalContent").innerHTML = `
          <div class="result-card">
            <div class="result-top">
              <div>
                <div class="doc-meta">
                  ${statusBadge(data.status)}
                  <span class="kv">Score: ${escapeHtml(score)}/100</span>
                  <span class="kv">Fecha: ${escapeHtml(formatDate(data.created_at))}</span>
                  <span class="kv">Tipo: ${escapeHtml(data.document_type || "-")}</span>
                </div>
              </div>
              <button class="export-link" type="button" data-export-id="${escapeHtml(data.id)}">Exportar JSON</button>
            </div>

            <div class="progress"><div style="width:${score}%; background:${color}"></div></div>
            <div class="summary"><strong>Resumen:</strong> ${escapeHtml(data.summary || "")}</div>

            <h3 style="margin:18px 0 0;">Findings</h3>
            ${findings.length ? `<ul class="findings">
              ${findings.map((f) => `
                <li>
                  <span class="severity ${severityClass(f.severity)}">[${escapeHtml((f.severity || "").toUpperCase())}]</span>
                  ${escapeHtml(f.message || f.code || "")}
                  ${f.hint ? `<div class="muted">${escapeHtml(f.hint)}</div>` : ""}
                </li>
              `).join("")}
            </ul>` : `<div class="empty-state"><strong>Sin hallazgos</strong>No se han detectado incidencias relevantes.</div>`}
          </div>
        `;
        const exportButton = $("modalContent").querySelector("[data-export-id]");
        if (exportButton) {
          exportButton.addEventListener("click", () => downloadExport(exportButton.dataset.exportId));
        }
        $("modal").classList.add("open");
        $("modal").setAttribute("aria-hidden", "false");
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) alert("No se pudo abrir el análisis.");
      }
    }

    async function downloadExport(id) {
      const requestToken = authToken, requestGeneration = sessionGeneration;
      try {
        const response = await apiFetch("/analyses/" + encodeURIComponent(id) + "/export");
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        if (!response.ok) throw new Error("No se pudo exportar este análisis.");
        const blob = await response.blob();
        if (!isCurrentSession(requestToken, requestGeneration)) return;
        const objectUrl = URL.createObjectURL(blob);
        try {
          const link = document.createElement("a");
          link.href = objectUrl;
          link.download = "analysis_" + id + ".json";
          document.body.appendChild(link);
          link.click();
          link.remove();
        } finally {
          URL.revokeObjectURL(objectUrl);
        }
      } catch (error) {
        if (isCurrentSession(requestToken, requestGeneration)) {
          alert(error.message || "No se pudo descargar el informe.");
        }
      }
    }

    function closeModal() {
      $("modal").classList.remove("open");
      $("modal").setAttribute("aria-hidden", "true");
    }

    function resetFilters() {
      $("f_filename").value = "";
      $("f_minscore").value = "";
      $("f_status").value = "";
      offset = 0;
      loadAnalyses(false);
    }

    document.addEventListener("DOMContentLoaded", async () => {
      $("loginForm").addEventListener("submit", login);
      $("btnLogout").addEventListener("click", logout);
      $("staffForm").addEventListener("submit", addStaff);
      $("inviteAcceptForm").addEventListener("submit", acceptInvite);
      $("passwordForm").addEventListener("submit", updatePassword);
      $("btnRefreshStaff").addEventListener("click", loadStaff);
      $("btnAnalyze").addEventListener("click", analyze);
      $("btnRefresh").addEventListener("click", () => loadAnalyses(false));
      $("btnApply").addEventListener("click", () => loadAnalyses(true));
      $("btnClear").addEventListener("click", resetFilters);
      $("btnPrev").addEventListener("click", () => {
        offset = Math.max(0, offset - limit);
        loadAnalyses(false);
      });
      $("btnNext").addEventListener("click", () => {
        if (offset + limit >= total) return;
        offset += limit;
        loadAnalyses(false);
      });
      $("modalClose").addEventListener("click", closeModal);
      $("modalBackdrop").addEventListener("click", closeModal);
      document.addEventListener("keydown", (event) => {
        if (event.key === "Escape") closeModal();
      });

      $("file").addEventListener("change", () => {
        const file = $("file").files[0];
        $("selectedFile").textContent = file ? file.name : "Ningún archivo seleccionado";
      });

      const dropZone = $("dropZone");
      dropZone.addEventListener("dragover", (event) => {
        event.preventDefault();
        dropZone.style.borderColor = "rgba(125, 211, 252, 0.85)";
      });
      dropZone.addEventListener("dragleave", () => {
        dropZone.style.borderColor = "rgba(125, 211, 252, 0.34)";
      });
      dropZone.addEventListener("drop", (event) => {
        event.preventDefault();
        dropZone.style.borderColor = "rgba(125, 211, 252, 0.34)";
        const file = event.dataTransfer.files[0];
        if (!file) return;
        const dataTransfer = new DataTransfer();
        dataTransfer.items.add(file);
        $("file").files = dataTransfer.files;
        $("selectedFile").textContent = file.name;
      });

      initializeInvite();
      await checkHealth();
      setInterval(checkHealth, 10000);
    });
