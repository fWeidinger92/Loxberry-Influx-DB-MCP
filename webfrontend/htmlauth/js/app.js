/* InfluxDB MCP - LoxBerry plugin web interface. Plain JavaScript, no build step.
 * All dynamic text is inserted as text nodes (never as HTML) to prevent injection via
 * measurement names, tag values or log lines. */
(function () {
  'use strict';

  var C = window.IMCP || { lang: {}, tab: 'dashboard' };
  var L = C.lang || {};

  function t(key, fallback) { return L[key] || fallback || key; }

  // ------------------------------------------------------------------ DOM helpers
  function h(tag, attrs) {
    var el = document.createElement(tag);
    attrs = attrs || {};
    Object.keys(attrs).forEach(function (k) {
      var v = attrs[k];
      if (v === undefined || v === null || v === false) { return; }
      if (k === 'class') { el.className = v; }
      else if (k === 'text') { el.textContent = v; }
      else if (k.indexOf('on') === 0 && typeof v === 'function') { el.addEventListener(k.substring(2), v); }
      else if (k === 'value') { el.value = v; }
      else if (k === 'checked') { el.checked = !!v; }
      else { el.setAttribute(k, v === true ? '' : v); }
    });
    if (/^(input|select|textarea|button)$/.test(tag)) { el.setAttribute('data-role', 'none'); }
    for (var i = 2; i < arguments.length; i++) { append(el, arguments[i]); }
    return el;
  }

  function append(el, child) {
    if (child === null || child === undefined || child === false) { return; }
    if (Array.isArray(child)) { child.forEach(function (c) { append(el, c); }); return; }
    el.appendChild(child instanceof Node ? child : document.createTextNode(String(child)));
  }

  function clear(el) { while (el.firstChild) { el.removeChild(el.firstChild); } return el; }
  function content() { return document.getElementById('imcp-content'); }

  function message(text, type) {
    var box = document.getElementById('imcp-messages');
    var m = h('div', { class: 'imcp-msg imcp-msg-' + (type || 'info') }, text,
      h('button', { class: 'imcp-msg-close', type: 'button', 'aria-label': t('COMMON.CLOSE'), onclick: function () { m.remove(); } }, '\u00d7'));
    box.appendChild(m);
    if (type !== 'error') { setTimeout(function () { m.remove(); }, 6000); }
    window.scrollTo(0, 0);
  }

  // ------------------------------------------------------------------ backend calls
  function api(action, payload) {
    return fetch('ajax.php?action=' + encodeURIComponent(action), {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Requested-With': 'influxdbmcp' },
      body: JSON.stringify(payload || {})
    }).then(function (r) {
      return r.json().catch(function () { throw new Error('HTTP ' + r.status); });
    }).then(function (data) {
      if (!data.ok) { throw new Error(data.error || t('COMMON.ERROR')); }
      return data;
    });
  }

  function run(button, promise, okText) {
    if (button) { button.disabled = true; button.classList.add('imcp-busy'); }
    return promise.then(function (res) {
      if (okText) { message(okText, 'ok'); }
      return res;
    }).catch(function (e) {
      message(e.message, 'error');
      throw e;
    }).finally(function () {
      if (button) { button.disabled = false; button.classList.remove('imcp-busy'); }
    });
  }

  function btn(label, onclick, cls) {
    return h('button', { type: 'button', class: 'imcp-btn ' + (cls || ''), onclick: onclick }, label);
  }

  function field(label, input, hint) {
    return h('label', { class: 'imcp-field' }, h('span', { class: 'imcp-label' }, label), input,
      hint ? h('small', { class: 'imcp-hint' }, hint) : null);
  }

  function str(v) { return v === null || v === undefined ? '' : String(v); }
  function textInput(value, attrs) { return h('input', Object.assign({ type: 'text', value: str(value) }, attrs || {})); }
  function numInput(value, attrs) { return h('input', Object.assign({ type: 'number', value: str(value) }, attrs || {})); }
  function checkbox(checked) { return h('input', { type: 'checkbox', checked: checked }); }
  function textarea(value, rows) { return h('textarea', { rows: rows || 3, value: str(value) }); }

  function select(options, value) {
    var s = h('select');
    options.forEach(function (o) {
      var opt = Array.isArray(o) ? o : [o, o];
      var el = h('option', { value: opt[0] }, opt[1]);
      if (String(opt[0]) === str(value)) { el.selected = true; }
      s.appendChild(el);
    });
    return s;
  }

  function lines(text) { return String(text || '').split('\n').map(function (s) { return s.trim(); }).filter(Boolean); }

  function kvParse(text, sep) {
    var out = {};
    String(text || '').split(sep || '\n').map(function (s) { return s.trim(); }).filter(Boolean).forEach(function (line) {
      var i = line.indexOf('=');
      if (i > 0) { out[line.substring(0, i).trim()] = line.substring(i + 1).trim(); }
    });
    return out;
  }

  function kvFormat(obj, sep) {
    return Object.keys(obj || {}).map(function (k) { return k + '=' + obj[k]; }).join(sep || '\n');
  }

  function numOrNull(v) { return v === '' || v === null || v === undefined || isNaN(Number(v)) ? null : Number(v); }

  function card(title) {
    var body = h('div', { class: 'imcp-card-body' });
    var el = h('section', { class: 'imcp-card' }, h('h3', null, title), body);
    el.body = body;
    return el;
  }

  function badge(text, cls) { return h('span', { class: 'imcp-badge imcp-badge-' + cls }, text); }

  function copyButton(getText) {
    return btn(t('COMMON.COPY'), function () {
      var text = getText();
      var done = function () { message(t('COMMON.COPIED'), 'ok'); };
      if (navigator.clipboard && window.isSecureContext) {
        navigator.clipboard.writeText(text).then(done);
      } else {
        var ta = h('textarea', { value: text });
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        done();
      }
    }, 'imcp-btn-small');
  }

  function codeBlock(text) {
    return h('div', { class: 'imcp-code' }, h('pre', null, text), copyButton(function () { return text; }));
  }

  function download(name, text) {
    var blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    var a = h('a', { href: URL.createObjectURL(blob), download: name });
    document.body.appendChild(a);
    a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
  }

  function pickFile(accept) {
    return new Promise(function (resolve) {
      var input = h('input', { type: 'file', accept: accept, style: 'display:none' });
      input.addEventListener('change', function () {
        var f = input.files[0];
        if (!f) { return; }
        var reader = new FileReader();
        reader.onload = function () { resolve({ name: f.name, text: reader.result }); };
        reader.readAsText(f);
        input.remove();
      });
      document.body.appendChild(input);
      input.click();
    });
  }

  function modal(title, body, actions) {
    var overlay = h('div', { class: 'imcp-modal-overlay' });
    var close = function () { overlay.remove(); };
    var box = h('div', { class: 'imcp-modal', role: 'dialog', 'aria-modal': 'true' },
      h('div', { class: 'imcp-modal-head' }, h('h3', null, title), btn('\u00d7', close, 'imcp-btn-small')),
      h('div', { class: 'imcp-modal-body' }, body),
      h('div', { class: 'imcp-actions' }, (actions || []).concat([btn(t('COMMON.CLOSE'), close)])));
    overlay.appendChild(box);
    overlay.addEventListener('click', function (e) { if (e.target === overlay) { close(); } });
    document.body.appendChild(overlay);
    return close;
  }

  function checkList(checks) {
    return h('ul', { class: 'imcp-checks' }, (checks || []).map(function (c) {
      var cls = c.ok === true ? 'ok' : (c.ok === false ? 'fail' : 'unknown');
      var icon = c.ok === true ? '\u2714' : (c.ok === false ? '\u2716' : '?');
      return h('li', { class: 'imcp-check-' + cls }, h('span', { class: 'imcp-check-icon' }, icon), ' ',
        h('strong', null, c.check), ': ', typeof c.detail === 'string' ? c.detail : JSON.stringify(c.detail));
    }));
  }

  function fmtTime(s) {
    if (!s) { return '-'; }
    var d = new Date(s);
    return isNaN(d.getTime()) ? s : d.toLocaleString();
  }

  function fmtVal(v) {
    if (v === null || v === undefined) { return '-'; }
    if (typeof v === 'number') { return String(Math.round(v * 1000) / 1000); }
    return String(v);
  }

  function restartHint() {
    var box = document.getElementById('imcp-messages');
    var m = h('div', { class: 'imcp-msg imcp-msg-ok' }, t('COMMON.RESTART_HINT'), ' ',
      btn(t('COMMON.RESTART_NOW'), function (e) {
        run(e.target, api('service', { action: 'restart' }), t('MCP.RESTART') + ': OK').then(function () { m.remove(); });
      }, 'imcp-btn-small'));
    box.appendChild(m);
    window.scrollTo(0, 0);
  }

  // ------------------------------------------------------------------ dashboard
  function renderDashboard(root) {
    var grid = h('div', { class: 'imcp-grid' });
    root.appendChild(h('div', { class: 'imcp-actions' }, btn(t('COMMON.REFRESH'), function () { load(); })));
    root.appendChild(grid);

    function row(label, value) { return h('div', { class: 'imcp-kv' }, h('span', null, label), h('strong', null, value)); }

    function load() {
      clear(grid).appendChild(h('p', null, t('COMMON.LOADING')));
      api('status').then(function (s) {
        clear(grid);
        var rt = s.runtime || {};
        var active = s.service.active === 'active';
        var svc = card(t('DASH.SERVICE'));
        svc.body.appendChild(row(t('DASH.SERVICE'), badge(s.service.active + ' / ' + s.service.enabled, active ? 'ok' : 'fail')));
        svc.body.appendChild(row(t('DASH.VERSION'), s.version));
        svc.body.appendChild(row(t('DASH.TOKENS'), String(s.tokens)));
        svc.body.appendChild(row(t('DASH.TOOL_CALLS'), String(rt.tool_calls || 0)));
        grid.appendChild(svc);

        var db = card(t('DASH.INFLUX'));
        if (s.influx.ok) {
          db.body.appendChild(row(t('DASH.INFLUX'), badge(t('DASH.CONNECTED') + ' (InfluxDB ' + s.influx.version + ', ' + s.influx.latency_ms + ' ms)', 'ok')));
          db.body.appendChild(row(t('DASH.MEASUREMENTS'), String(s.influx.measurements)));
          db.body.appendChild(row(t('DASH.MAPPED'), String(s.influx.mapped_measurements)));
          db.body.appendChild(row(t('DASH.UNMAPPED'), badge(String(s.influx.unmapped_measurements), s.influx.unmapped_measurements ? 'warn' : 'ok')));
        } else {
          db.body.appendChild(row(t('DASH.INFLUX'), badge(t('DASH.NOT_CONNECTED'), 'fail')));
          db.body.appendChild(h('p', { class: 'imcp-error' }, s.influx.error));
        }
        if (!s.password_set) { db.body.appendChild(h('p', { class: 'imcp-warn' }, t('DASH.NO_PASSWORD'))); }
        grid.appendChild(db);

        var cat = card(t('NAV.MEASUREMENTS'));
        cat.body.appendChild(row(t('DASH.CATALOG'), s.catalog.confirmed + ' / ' + s.catalog.suspected));
        cat.body.appendChild(row(t('DASH.LAST_QUERY'), fmtTime(rt.last_successful_query)));
        if (rt.last_error) {
          cat.body.appendChild(row(t('DASH.LAST_ERROR'), fmtTime(rt.last_error_at)));
          cat.body.appendChild(h('p', { class: 'imcp-error' }, rt.last_error));
        }
        grid.appendChild(cat);

        var ep = card(t('DASH.ENDPOINT'));
        ep.body.appendChild(codeBlock(s.endpoint));
        grid.appendChild(ep);
      }).catch(function (e) { clear(grid).appendChild(h('p', { class: 'imcp-error' }, e.message)); });
    }
    load();
  }

  // ------------------------------------------------------------------ database settings
  function renderDatabase(root) {
    root.appendChild(h('p', { class: 'imcp-intro' }, t('DB.INTRO')));
    var holder = h('div');
    root.appendChild(holder);
    api('settings_get').then(function (res) {
      var s = res.settings.influx;
      var f = {
        scheme: select([['https', 'HTTPS'], ['http', 'HTTP']], s.scheme),
        host: textInput(s.host, { required: true }),
        port: numInput(s.port, { min: 1, max: 65535 }),
        database: textInput(s.database),
        username: textInput(s.username, { autocomplete: 'off' }),
        password: h('input', { type: 'password', autocomplete: 'new-password', placeholder: res.password_set ? '\u2022\u2022\u2022\u2022\u2022\u2022' : '' }),
        clear: checkbox(false),
        verify_tls: checkbox(s.verify_tls),
        hostname_check: select([['auto', t('DB.HOSTCHECK_AUTO')], ['on', t('DB.HOSTCHECK_ON')], ['off', t('DB.HOSTCHECK_OFF')]], s.tls_hostname_check || 'auto'),
        timeout_seconds: numInput(s.timeout_seconds, { min: 1, max: 300 }),
        max_rows: numInput(s.max_rows, { min: 10 }),
        max_raw_points: numInput(s.max_raw_points, { min: 1000 }),
        max_concurrent_queries: numInput(s.max_concurrent_queries, { min: 1, max: 16 }),
        allowed: textarea((s.allowed_measurements || []).join('\n')),
        denied: textarea((s.denied_measurements || []).join('\n')),
        enforce: checkbox(s.enforce_read_only_user)
      };
      var tlsWarn = h('p', { class: 'imcp-warn' }, t('DB.VERIFY_TLS_WARN'));
      tlsWarn.hidden = s.verify_tls;
      f.verify_tls.addEventListener('change', function () { tlsWarn.hidden = f.verify_tls.checked; });

      function payload() {
        return {
          settings: { influx: {
            scheme: f.scheme.value, host: f.host.value.trim(), port: Number(f.port.value),
            database: f.database.value.trim(), username: f.username.value.trim(), verify_tls: f.verify_tls.checked,
            tls_hostname_check: f.hostname_check.value,
            timeout_seconds: Number(f.timeout_seconds.value), max_rows: Number(f.max_rows.value),
            max_raw_points: Number(f.max_raw_points.value), max_concurrent_queries: Number(f.max_concurrent_queries.value),
            allowed_measurements: lines(f.allowed.value), denied_measurements: lines(f.denied.value),
            enforce_read_only_user: f.enforce.checked
          } },
          password: f.password.value || undefined,
          clear_password: f.clear.checked
        };
      }

      var caStatus = h('span');
      function showCa(file) { clear(caStatus).appendChild(document.createTextNode(file ? t('DB.CA_CUSTOM') + file : t('DB.CA_NONE'))); }
      showCa(s.ca_file);
      function caUploaded(r) {
        showCa('ca.crt');
        if (r.pinned) { message(t('DB.CA_PINNED'), 'info'); }
      }

      var conn = card(t('NAV.DATABASE'));
      conn.body.appendChild(h('div', { class: 'imcp-form' },
        field(t('DB.SCHEME'), f.scheme), field(t('DB.HOST'), f.host, t('DB.HOST_HINT')), field(t('DB.PORT'), f.port),
        field(t('DB.DATABASE'), f.database), field(t('DB.USERNAME'), f.username),
        field(t('DB.PASSWORD'), f.password, res.password_set ? t('DB.PASSWORD_SET') : null),
        res.password_set ? field(t('DB.PASSWORD_CLEAR'), f.clear) : null));
      conn.body.appendChild(h('p', { class: 'imcp-hint' }, t('DB.CREATE_USER_HINT')));

      var tls = card('TLS');
      tls.body.appendChild(h('div', { class: 'imcp-form' }, field(t('DB.VERIFY_TLS'), f.verify_tls),
        field(t('DB.CA'), caStatus), field(t('DB.HOSTCHECK'), f.hostname_check, t('DB.HOSTCHECK_HINT'))));
      tls.body.appendChild(tlsWarn);
      tls.body.appendChild(h('div', { class: 'imcp-actions' },
        btn(t('DB.CA_UPLOAD'), function (e) {
          var b = e.target;
          pickFile('.pem,.crt,.cer').then(function (file) {
            run(b, api('ca_upload', { pem: file.text }), t('COMMON.SAVED')).then(caUploaded);
          });
        }),
        btn(t('DB.CA_STATS4LOX'), function (e) {
          run(e.target, api('ca_upload', { from_stats4lox: true }), t('COMMON.SAVED')).then(caUploaded);
        }),
        btn(t('DB.CA_REMOVE'), function (e) {
          run(e.target, api('ca_remove'), t('COMMON.SAVED')).then(function () { showCa(''); });
        })));

      var limits = card('Limits');
      limits.body.appendChild(h('div', { class: 'imcp-form' },
        field(t('DB.TIMEOUT'), f.timeout_seconds), field(t('DB.MAX_ROWS'), f.max_rows),
        field(t('DB.MAX_RAW'), f.max_raw_points), field(t('DB.CONCURRENCY'), f.max_concurrent_queries),
        field(t('DB.ALLOWED'), f.allowed), field(t('DB.DENIED'), f.denied), field(t('DB.ENFORCE'), f.enforce)));

      var result = h('div');
      var actions = h('div', { class: 'imcp-actions' },
        btn(t('DB.DETECT'), function (e) {
          run(e.target, api('detect')).then(function (d) {
            if (!d.stats4lox && !d.port_open) { message(t('DB.NOT_DETECTED'), 'warn'); return; }
            if (d.scheme) { f.scheme.value = d.scheme; }
            if (d.host) { f.host.value = d.host; }
            if (d.port) { f.port.value = d.port; }
            if (d.database) { f.database.value = d.database; }
            message(t('DB.DETECTED'), 'ok');
          });
        }),
        btn(t('DB.TEST'), function (e) {
          run(e.target, api('test_connection', payload())).then(function (r) {
            clear(result).appendChild(checkList([{ check: t('DB.TEST'), ok: r.connected,
              detail: r.connected ? 'InfluxDB ' + r.version + ', ' + r.measurements + ' measurements, ' + r.latency_ms + ' ms' : r.error }]));
          });
        }),
        btn(t('COMMON.SAVE'), function (e) {
          run(e.target, api('settings_set', payload())).then(function () {
            f.password.value = '';
            restartHint();
          });
        }, 'imcp-btn-primary'));
      clear(holder);
      holder.appendChild(h('div', { class: 'imcp-grid' }, conn, tls, limits));
      holder.appendChild(actions);
      holder.appendChild(result);
    }).catch(function (e) { holder.appendChild(h('p', { class: 'imcp-error' }, e.message)); });
  }

  // ------------------------------------------------------------------ MCP & access
  function renderMcp(root) {
    root.appendChild(h('p', { class: 'imcp-intro' }, t('MCP.INTRO')));
    var holder = h('div');
    root.appendChild(holder);
    Promise.all([api('status'), api('settings_get'), api('token_list'), api('client_config')]).then(function (r) {
      var status = r[0], settings = r[1].settings, tokens = r[2].tokens, clients = r[3];
      var m = settings.mcp, lg = settings.logging;

      var svc = card(t('MCP.STATUS'));
      function svcAction(action) {
        return function (e) {
          run(e.target, api('service', { action: action }), t('MCP.' + action.toUpperCase(), action) + ': OK').then(function () {
            setTimeout(renderTab, 1500);
          });
        };
      }
      svc.body.appendChild(h('p', null, badge(status.service.active + ' / ' + status.service.enabled, status.service.active === 'active' ? 'ok' : 'fail')));
      svc.body.appendChild(h('div', { class: 'imcp-actions' },
        btn(t('MCP.START'), svcAction('start')), btn(t('MCP.STOP'), svcAction('stop')),
        btn(t('MCP.RESTART'), svcAction('restart')),
        status.service.enabled === 'enabled' ? btn(t('MCP.DISABLE'), svcAction('disable')) : btn(t('MCP.ENABLE'), svcAction('enable'))));
      svc.body.appendChild(field(t('MCP.ENDPOINT'), codeBlock(status.endpoint)));

      var f = {
        public_base_url: textInput(m.public_base_url, { placeholder: 'https://loxberry' }),
        allowed_hosts: textarea((m.allowed_hosts || []).join('\n')),
        allow_any_host: checkbox(m.allow_any_host),
        allowed_origins: textarea((m.allowed_origins || []).join('\n')),
        require_https: checkbox(m.require_https),
        timezone: textInput(m.timezone),
        level: select(['DEBUG', 'INFO', 'WARNING', 'ERROR'], lg.level),
        log_queries: checkbox(lg.log_queries)
      };
      var sec = card('Security & Logging');
      sec.body.appendChild(h('div', { class: 'imcp-form' },
        field(t('MCP.PUBLIC_BASE'), f.public_base_url), field(t('MCP.ALLOWED_HOSTS'), f.allowed_hosts),
        field(t('MCP.ALLOW_ANY_HOST'), f.allow_any_host), field(t('MCP.ALLOWED_ORIGINS'), f.allowed_origins),
        field(t('MCP.REQUIRE_HTTPS'), f.require_https), field(t('MCP.TIMEZONE'), f.timezone),
        field(t('MCP.LOGLEVEL'), f.level), field(t('MCP.LOG_QUERIES'), f.log_queries)));
      sec.body.appendChild(h('div', { class: 'imcp-actions' }, btn(t('COMMON.SAVE'), function (e) {
        run(e.target, api('settings_set', { settings: {
          mcp: { public_base_url: f.public_base_url.value.trim(), allowed_hosts: lines(f.allowed_hosts.value),
                 allow_any_host: f.allow_any_host.checked, allowed_origins: lines(f.allowed_origins.value),
                 require_https: f.require_https.checked, timezone: f.timezone.value.trim() || 'Europe/Berlin' },
          logging: { level: f.level.value, log_queries: f.log_queries.checked } } })).then(restartHint);
      }, 'imcp-btn-primary')));

      var tok = card(t('MCP.TOKENS'));
      var created = h('div');
      var name = textInput('', { placeholder: t('MCP.TOKEN_NAME'), maxlength: 80 });
      var tbody = h('tbody');
      var table = h('table', { class: 'imcp-table' }, h('thead', null, h('tr', null,
        h('th', null, t('BLD.NAME')), h('th', null, 'Prefix'), h('th', null, t('MCP.TOKEN_CREATED_AT')),
        h('th', null, t('MCP.TOKEN_LAST_USED')), h('th'))), tbody);
      function drawTokens(list) {
        clear(tbody);
        if (!list.length) { tbody.appendChild(h('tr', null, h('td', { colspan: 5 }, t('MCP.TOKEN_NONE')))); }
        list.forEach(function (tk) {
          tbody.appendChild(h('tr', null, h('td', null, tk.name), h('td', null, h('code', null, tk.prefix + '\u2026')),
            h('td', null, fmtTime(tk.created)), h('td', null, fmtTime(tk.last_used)),
            h('td', null, btn(t('MCP.TOKEN_REVOKE'), function (e) {
              if (!window.confirm(t('COMMON.CONFIRM'))) { return; }
              run(e.target, api('token_revoke', { id: tk.id })).then(renderTab);
            }, 'imcp-btn-small imcp-btn-danger'))));
        });
      }
      drawTokens(tokens);
      tok.body.appendChild(h('div', { class: 'imcp-actions' }, name, btn(t('MCP.TOKEN_CREATE'), function (e) {
        run(e.target, api('token_create', { name: name.value })).then(function (res) {
          clear(created).appendChild(h('div', { class: 'imcp-msg imcp-msg-warn' }, h('p', null, t('MCP.TOKEN_CREATED')), codeBlock(res.token)));
          name.value = '';
          return api('token_list').then(function (lr) { drawTokens(lr.tokens); });
        });
      }, 'imcp-btn-primary')));
      tok.body.appendChild(created);
      tok.body.appendChild(h('div', { class: 'imcp-scroll' }, table));
      if (tokens.length) {
        tok.body.appendChild(h('div', { class: 'imcp-actions' }, btn(t('MCP.TOKEN_REVOKE_ALL'), function (e) {
          if (!window.confirm(t('COMMON.CONFIRM'))) { return; }
          run(e.target, api('token_revoke', { all: true })).then(renderTab);
        }, 'imcp-btn-danger')));
      }

      var cl = card(t('MCP.CLIENTS'));
      cl.body.appendChild(field(t('MCP.CLIENT_VSCODE'), codeBlock(clients.vscode_mcp_json)));
      cl.body.appendChild(field(t('MCP.CLIENT_CLAUDE'), codeBlock(clients.claude_code_cli)));
      cl.body.appendChild(field(t('MCP.CLIENT_CLAUDE_JSON'), codeBlock(clients.claude_code_mcp_json)));
      cl.body.appendChild(h('p', { class: 'imcp-hint' }, t('MCP.CLIENT_NOTE')));

      clear(holder).appendChild(h('div', { class: 'imcp-grid' }, svc, sec));
      holder.appendChild(tok);
      holder.appendChild(cl);
    }).catch(function (e) { holder.appendChild(h('p', { class: 'imcp-error' }, e.message)); });
  }

  // ------------------------------------------------------------------ measurements
  function renderMeasurements(root) {
    root.appendChild(h('p', { class: 'imcp-intro' }, t('MEAS.INTRO')));
    var state = { rows: [], building: null, catalog: null, selected: {} };
    var filter = textInput('', { placeholder: t('MEAS.FILTER') });
    var statusSel = select([['', t('MEAS.STATUS_ALL')], ['unmapped', t('MEAS.STATUS_UNMAPPED')],
      ['suspected', t('MEAS.STATUS_SUSPECTED')], ['confirmed', t('MEAS.STATUS_CONFIRMED')], ['unknown', t('MEAS.STATUS_UNKNOWN')]], '');
    var tableHolder = h('div', { class: 'imcp-scroll' }, h('p', null, t('MEAS.NO_SCAN')));
    var orphanHolder = h('div');
    var info = h('span', { class: 'imcp-hint' });

    root.appendChild(h('div', { class: 'imcp-actions' },
      btn(t('MEAS.SCAN'), function (e) { scan(e.target); }, 'imcp-btn-primary'), filter, statusSel, info));
    root.appendChild(h('div', { class: 'imcp-actions' },
      btn(t('MEAS.SELECT_ALL'), function () {
        visibleRows().forEach(function (r) { state.selected[r.key] = true; });
        draw();
      }, 'imcp-btn-small'),
      btn(t('MEAS.APPLY_SUGGESTIONS'), function (e) {
        var sugg = state.rows.filter(function (r) { return state.selected[r.key] && !r.meta && r.suggestion.semantic_type; })
          .map(function (r) { return r.suggestion; });
        run(e.target, api('catalog_apply_suggestions', { suggestions: sugg }), t('COMMON.SAVED')).then(function () { scan(); });
      }),
      btn(t('MEAS.CONFIRM_SELECTED'), function (e) {
        var ids = state.rows.filter(function (r) { return state.selected[r.key] && r.meta; }).map(function (r) { return r.meta.id; });
        run(e.target, api('catalog_set_status', { ids: ids, status: 'confirmed' }), t('COMMON.SAVED')).then(function () { scan(); });
      }),
      btn(t('COMMON.EXPORT') + ' YAML', function (e) {
        run(e.target, api('catalog_export', { format: 'yaml' })).then(function (r) { download('measurements.yaml', r.content); });
      }),
      btn(t('COMMON.EXPORT') + ' JSON', function (e) {
        run(e.target, api('catalog_export', { format: 'json' })).then(function (r) { download('measurements.json', r.content); });
      }),
      btn(t('COMMON.IMPORT'), function (e) {
        var b = e.target;
        pickFile('.yaml,.yml,.json').then(function (file) {
          var merge = window.confirm(t('MEAS.IMPORT_MERGE') + '?');
          run(b, api('catalog_import', { text: file.text, merge: merge }), t('COMMON.SAVED')).then(function () { scan(); });
        });
      })));
    root.appendChild(tableHolder);
    root.appendChild(orphanHolder);
    filter.addEventListener('input', draw);
    statusSel.addEventListener('change', draw);

    function rowStatus(r) { return r.meta ? r.meta.mapping_status : 'unmapped'; }

    function visibleRows() {
      var q = filter.value.toLowerCase();
      var st = statusSel.value;
      return state.rows.filter(function (r) {
        if (st && rowStatus(r) !== st) { return false; }
        if (!q) { return true; }
        var m = r.meta || {};
        var text = [r.measurement, r.field, m.display_name, m.room, m.semantic_type, (r.tags.room || []).join(' '),
          (r.tags.name || []).join(' '), r.suggestion.semantic_type].join(' ').toLowerCase();
        return text.indexOf(q) >= 0;
      });
    }

    function statusBadge(s) {
      var cls = { confirmed: 'ok', suspected: 'warn', unknown: 'neutral', unmapped: 'fail' }[s] || 'neutral';
      var label = { confirmed: t('MEAS.STATUS_CONFIRMED'), suspected: t('MEAS.STATUS_SUSPECTED'),
        unknown: t('MEAS.STATUS_UNKNOWN'), unmapped: t('MEAS.STATUS_UNMAPPED') }[s] || s;
      return badge(label, cls);
    }

    function draw() {
      var rows = visibleRows();
      info.textContent = rows.length + ' / ' + state.rows.length;
      var thead = h('thead', null, h('tr', null, h('th'), h('th', null, t('MEAS.COL_MEASUREMENT')), h('th', null, t('MEAS.COL_FIELD')),
        h('th', null, t('MEAS.COL_TYPE')), h('th', null, t('MEAS.COL_TAGS')), h('th', null, t('MEAS.COL_LAST')),
        h('th', null, t('MEAS.COL_STATUS')), h('th', null, t('MEAS.COL_SEMANTIC')), h('th', null, t('MEAS.COL_ROOM')),
        h('th', null, t('MEAS.COL_UNIT')), h('th')));
      var tbody = h('tbody');
      rows.slice(0, 1000).forEach(function (r) {
        var cb = checkbox(!!state.selected[r.key]);
        cb.addEventListener('change', function () { state.selected[r.key] = cb.checked; });
        var m = r.meta;
        var sg = r.suggestion;
        var sem = m && m.semantic_type ? m.semantic_type
          : (sg.semantic_type ? h('em', { title: (sg.reasons || []).join('; ') }, '\u2192 ' + sg.semantic_type) : '-');
        var tags = ['room', 'name', 'source'].filter(function (k) { return r.tags[k]; })
          .map(function (k) { return k + '=' + r.tags[k].slice(0, 2).join('|'); }).join(', ');
        tbody.appendChild(h('tr', { class: m ? '' : 'imcp-unmapped' }, h('td', null, cb),
          h('td', null, m && m.display_name ? [r.measurement, h('br'), h('small', null, m.display_name)] : r.measurement),
          h('td', null, r.field), h('td', null, r.type), h('td', null, h('small', null, tags)),
          h('td', null, fmtVal(r.sample.last)), h('td', null, statusBadge(rowStatus(r))), h('td', null, sem),
          h('td', null, (m && m.room) || (sg.room ? h('em', null, sg.room) : '-')),
          h('td', null, (m && m.unit) || (sg.unit ? h('em', null, sg.unit) : '')),
          h('td', { class: 'imcp-nowrap' }, btn(t('COMMON.EDIT'), function () { editMeta(r); }, 'imcp-btn-small'),
            btn(t('MEAS.SAMPLES'), function (e) { samples(e.target, r); }, 'imcp-btn-small'))));
      });
      clear(tableHolder).appendChild(h('table', { class: 'imcp-table' }, thead, tbody));
    }

    function samples(button, r) {
      run(button, api('sample_values', { measurement: r.measurement, field: r.field, start: '-30d', limit: 25 })).then(function (res) {
        var rows = [];
        (res.series || []).forEach(function (s) {
          s.points.forEach(function (p) { rows.push(h('tr', null, h('td', null, fmtTime(p[0])), h('td', null, fmtVal(p[1])))); });
        });
        modal(r.measurement + ' / ' + r.field, rows.length ? h('table', { class: 'imcp-table' }, h('tbody', null, rows)) : h('p', null, '-'));
      });
    }

    function editMeta(r) {
      var sg = r.suggestion;
      var m = r.meta || {
        measurement: r.measurement, field: r.field, tags: {}, display_name: sg.display_name, semantic_type: sg.semantic_type,
        category: sg.category, unit: sg.unit, data_type: sg.data_type, room: sg.room, recording_mode: sg.recording_mode,
        states: sg.states, mapping_status: 'suspected', source: 'manual'
      };
      var b = state.building || { rooms: [], floors: [], systems: [] };
      var cat = state.catalog || { semantic_types: {}, categories: [] };
      var opt = function (items) { return [['', '-']].concat(items.map(function (x) { return [x.id, x.id + (x.name ? ' - ' + x.name : '')]; })); };
      var rooms = opt(b.rooms);
      if (m.room && !b.rooms.some(function (x) { return x.id === m.room; })) { rooms.push([m.room, m.room + ' (?)']); }
      var f = {
        display_name: textInput(m.display_name), description: textarea(m.description, 2),
        room: select(rooms, m.room), floor: select(opt(b.floors), m.floor), system: select(opt(b.systems), m.system),
        category: select([''].concat(cat.categories || []), m.category),
        semantic_type: select([['', '-']].concat(Object.keys(cat.semantic_types || {}).map(function (k) {
          return [k, k + ' - ' + cat.semantic_types[k]];
        })), m.semantic_type),
        unit: textInput(m.unit), data_type: select(['unknown', 'float', 'integer', 'boolean', 'string'], m.data_type || 'unknown'),
        min_value: numInput(m.min_value, { step: 'any' }), max_value: numInput(m.max_value, { step: 'any' }),
        scale_factor: numInput(m.scale_factor, { step: 'any' }),
        states: textarea(kvFormat(m.states)), expected_interval: textInput(m.expected_interval, { placeholder: '5m' }),
        recording_mode: select(['unknown', 'periodic', 'event'], m.recording_mode || 'unknown'),
        relations: textarea((m.relations || []).map(function (x) { return x.type + ':' + x.target; }).join('\n')),
        tags: textarea(kvFormat(m.tags)), notes: textarea(m.notes, 2),
        mapping_status: select([['confirmed', t('MEAS.STATUS_CONFIRMED')], ['suspected', t('MEAS.STATUS_SUSPECTED')],
          ['unknown', t('MEAS.STATUS_UNKNOWN')]], m.mapping_status)
      };
      var form = h('div', { class: 'imcp-form' },
        h('p', null, h('strong', null, r.measurement), ' / ', r.field),
        field(t('MEAS.DISPLAY_NAME'), f.display_name), field(t('MEAS.DESCRIPTION'), f.description),
        field(t('MEAS.COL_SEMANTIC'), f.semantic_type), field(t('MEAS.CATEGORY'), f.category),
        field(t('MEAS.COL_ROOM'), f.room), field(t('MEAS.FLOOR'), f.floor), field(t('MEAS.SYSTEM'), f.system),
        field(t('MEAS.COL_UNIT'), f.unit), field(t('MEAS.DATA_TYPE'), f.data_type),
        field(t('MEAS.MIN'), f.min_value), field(t('MEAS.MAX'), f.max_value), field(t('MEAS.SCALE'), f.scale_factor),
        field(t('MEAS.STATES'), f.states), field(t('MEAS.INTERVAL'), f.expected_interval), field(t('MEAS.RECORDING'), f.recording_mode),
        field(t('MEAS.RELATIONS'), f.relations), field(t('MEAS.TAGS'), f.tags), field(t('MEAS.NOTES'), f.notes),
        field(t('MEAS.MAPPING_STATUS'), f.mapping_status));
      var close;
      var actions = [btn(t('COMMON.SAVE'), function (e) {
        var meta = {
          measurement: r.measurement, field: r.field, tags: kvParse(f.tags.value),
          display_name: f.display_name.value.trim(), description: f.description.value.trim(), room: f.room.value,
          floor: f.floor.value, system: f.system.value, category: f.category.value, semantic_type: f.semantic_type.value,
          unit: f.unit.value.trim(), data_type: f.data_type.value, min_value: numOrNull(f.min_value.value),
          max_value: numOrNull(f.max_value.value), scale_factor: numOrNull(f.scale_factor.value), states: kvParse(f.states.value),
          expected_interval: f.expected_interval.value.trim(), recording_mode: f.recording_mode.value,
          relations: lines(f.relations.value).map(function (l) {
            var i = l.indexOf(':');
            return { type: l.substring(0, i).trim(), target: l.substring(i + 1).trim() };
          }).filter(function (x) { return x.type && x.target; }),
          notes: f.notes.value.trim(), mapping_status: f.mapping_status.value, source: (r.meta && r.meta.source) || 'manual'
        };
        if (r.meta) { meta._old_id = r.meta.id; }
        run(e.target, api('catalog_save', { meta: meta }), t('COMMON.SAVED')).then(function () { close(); scan(); });
      }, 'imcp-btn-primary')];
      if (r.meta) {
        actions.push(btn(t('COMMON.DELETE'), function (e) {
          if (!window.confirm(t('COMMON.CONFIRM'))) { return; }
          run(e.target, api('catalog_delete', { id: r.meta.id }), t('COMMON.SAVED')).then(function () { close(); scan(); });
        }, 'imcp-btn-danger'));
      }
      close = modal(t('MEAS.EDIT_TITLE'), form, actions);
    }

    function scan(button) {
      clear(tableHolder).appendChild(h('p', null, t('MEAS.SCANNING')));
      return run(button, Promise.all([api('scan'), api('building_get'), api('catalog_get')])).then(function (r) {
        state.rows = r[0].series;
        state.building = r[1].building;
        state.catalog = r[2];
        draw();
        clear(orphanHolder);
        if (r[0].orphaned_metadata && r[0].orphaned_metadata.length) {
          orphanHolder.appendChild(h('h4', null, t('MEAS.ORPHANED')));
          orphanHolder.appendChild(h('ul', null, r[0].orphaned_metadata.map(function (o) { return h('li', null, o.id); })));
        }
      }).catch(function (e) { clear(tableHolder).appendChild(h('p', { class: 'imcp-error' }, e.message)); });
    }
    scan();
  }

  // ------------------------------------------------------------------ building
  function renderBuilding(root) {
    root.appendChild(h('p', { class: 'imcp-intro' }, t('BLD.INTRO')));
    var holder = h('div');
    root.appendChild(holder);

    function editableTable(columns, items) {
      var tbody = h('tbody');
      var table = h('table', { class: 'imcp-table imcp-edit-table' }, h('thead', null, h('tr', null,
        columns.map(function (c) { return h('th', null, c.label); }), h('th'))), tbody);
      function addRow(item) {
        var inputs = {};
        var tr = h('tr', null, columns.map(function (c) {
          var v = c.get ? c.get(item) : item[c.key];
          inputs[c.key] = c.type === 'number' ? numInput(v, { step: 'any' }) : textInput(v);
          return h('td', null, inputs[c.key]);
        }), h('td', null, btn('\u2716', function () { tr.remove(); }, 'imcp-btn-small imcp-btn-danger')));
        tr.inputs = inputs;
        tbody.appendChild(tr);
      }
      (items || []).forEach(addRow);
      return {
        el: h('div', null, h('div', { class: 'imcp-scroll' }, table), btn(t('COMMON.ADD'), function () { addRow({}); }, 'imcp-btn-small')),
        values: function () {
          return Array.prototype.map.call(tbody.children, function (tr) {
            var o = {};
            columns.forEach(function (c) {
              var raw = tr.inputs[c.key].value;
              o[c.key] = c.set ? c.set(raw) : (c.type === 'number' ? numOrNull(raw) : raw.trim());
            });
            return o;
          }).filter(function (o) { return o.id || o.source; });
        }
      };
    }

    function csv(v) { return (v || []).join(', '); }
    function fromCsv(v) { return v.split(',').map(function (s) { return s.trim(); }).filter(Boolean); }
    function params(v) {
      var o = kvParse(v, ';');
      Object.keys(o).forEach(function (k) { if (o[k] !== '' && !isNaN(Number(o[k]))) { o[k] = Number(o[k]); } });
      return o;
    }

    function draw(b) {
      clear(holder);
      var info = b.building || {};
      var gf = {};
      var general = card(t('BLD.GENERAL'));
      var form = h('div', { class: 'imcp-form' });
      [['name', 'NAME'], ['type', 'TYPE'], ['construction', 'CONSTRUCTION'], ['year_built', 'YEAR', 'number'],
        ['renovation', 'RENOVATION'], ['heated_area_m2', 'AREA', 'number'], ['insulation_standard', 'INSULATION'],
        ['location', 'LOCATION'], ['climate_notes', 'CLIMATE', 'area'], ['heating_summary', 'HEATING', 'area'],
        ['hot_water', 'HOTWATER', 'area'], ['ventilation', 'VENTILATION', 'area'], ['photovoltaic', 'PV', 'area'],
        ['battery', 'BATTERY', 'area'], ['special_features', 'SPECIAL', 'area'], ['notes', 'NOTES', 'area']].forEach(function (d) {
        gf[d[0]] = d[2] === 'number' ? numInput(info[d[0]], { step: 'any' }) : (d[2] === 'area' ? textarea(info[d[0]], 2) : textInput(info[d[0]]));
        gf[d[0]].kind = d[2];
        form.appendChild(field(t('BLD.' + d[1]), gf[d[0]]));
      });
      general.body.appendChild(form);

      var floors = editableTable([{ key: 'id', label: t('BLD.ID') }, { key: 'name', label: t('BLD.NAME') },
        { key: 'level', label: t('BLD.LEVEL'), type: 'number' }, { key: 'notes', label: t('BLD.NOTES') }], b.floors);
      var rooms = editableTable([{ key: 'id', label: t('BLD.ID') }, { key: 'name', label: t('BLD.NAME') },
        { key: 'floor', label: t('BLD.FLOOR') }, { key: 'area_m2', label: t('BLD.ROOM_AREA'), type: 'number' },
        { key: 'usage', label: t('BLD.USAGE') }, { key: 'heating', label: t('BLD.ROOM_HEATING') },
        { key: 'target_temperature', label: t('BLD.TARGET'), type: 'number' },
        { key: 'aliases', label: t('BLD.ALIASES'), get: function (x) { return csv(x.aliases); }, set: fromCsv },
        { key: 'notes', label: t('BLD.NOTES') }], b.rooms);
      var systems = editableTable([{ key: 'id', label: t('BLD.ID') }, { key: 'name', label: t('BLD.NAME') },
        { key: 'type', label: t('BLD.SYS_TYPE') }, { key: 'manufacturer', label: t('BLD.MANUFACTURER') },
        { key: 'model', label: t('BLD.MODEL') },
        { key: 'rooms', label: t('BLD.SYS_ROOMS'), get: function (x) { return csv(x.rooms); }, set: fromCsv },
        { key: 'parameters', label: t('BLD.PARAMETERS'), get: function (x) { return kvFormat(x.parameters, '; '); }, set: params },
        { key: 'notes', label: t('BLD.NOTES') }], b.systems);
      var relations = editableTable([{ key: 'source', label: t('BLD.SOURCE') }, { key: 'target', label: t('BLD.TARGET_ID') },
        { key: 'type', label: t('BLD.REL_TYPE') }, { key: 'description', label: t('BLD.DESCRIPTION') }], b.relations);

      holder.appendChild(general);
      [[t('BLD.FLOORS'), floors], [t('BLD.ROOMS'), rooms], [t('BLD.SYSTEMS'), systems], [t('BLD.RELATIONS'), relations]]
        .forEach(function (s) { var c = card(s[0]); c.body.appendChild(s[1].el); holder.appendChild(c); });
      holder.appendChild(h('div', { class: 'imcp-actions' },
        btn(t('COMMON.SAVE'), function (e) {
          var bi = {};
          Object.keys(gf).forEach(function (k) {
            var v = gf[k].value;
            bi[k] = gf[k].kind === 'number' ? numOrNull(v) : v.trim();
          });
          if (bi.year_built !== null) { bi.year_built = Math.round(bi.year_built); }
          var building = {
            version: 1, building: bi,
            floors: floors.values().map(function (x) { x.level = x.level === null ? null : Math.round(x.level); return x; }),
            rooms: rooms.values(), systems: systems.values(), relations: relations.values()
          };
          run(e.target, api('building_save', { building: building }), t('COMMON.SAVED'));
        }, 'imcp-btn-primary'),
        btn(t('COMMON.EXPORT') + ' YAML', function (e) {
          run(e.target, api('building_export', { format: 'yaml' })).then(function (r) { download('building.yaml', r.content); });
        }),
        btn(t('COMMON.EXPORT') + ' JSON', function (e) {
          run(e.target, api('building_export', { format: 'json' })).then(function (r) { download('building.json', r.content); });
        }),
        btn(t('COMMON.IMPORT'), function (e) {
          var bt = e.target;
          pickFile('.yaml,.yml,.json').then(function (file) {
            if (!window.confirm(t('COMMON.CONFIRM'))) { return; }
            run(bt, api('building_import', { text: file.text }), t('COMMON.SAVED')).then(load);
          });
        })));
    }

    function load() {
      api('building_get').then(function (r) { draw(r.building); })
        .catch(function (e) { holder.appendChild(h('p', { class: 'imcp-error' }, e.message)); });
    }
    load();
  }

  // ------------------------------------------------------------------ diagnostics
  function renderDiagnostics(root) {
    root.appendChild(h('p', { class: 'imcp-intro' }, t('DIAG.INTRO')));
    var out = h('div');
    function show(title, checks) {
      var c = card(title);
      c.body.appendChild(checkList(checks));
      clear(out).appendChild(c);
    }

    var token = h('input', { type: 'password', placeholder: t('DIAG.MCP_TOKEN'), autocomplete: 'off' });
    root.appendChild(h('div', { class: 'imcp-actions' },
      btn(t('DIAG.DB_TEST'), function (e) {
        run(e.target, api('test_connection')).then(function (r) {
          show(t('DIAG.DB_TEST'), [{ check: 'connection', ok: r.connected,
            detail: r.connected ? 'InfluxDB ' + r.version + ', ' + r.measurements + ' measurements, ' + r.latency_ms + ' ms' : r.error }]);
        });
      }),
      btn(t('DIAG.PERMISSIONS'), function (e) {
        run(e.target, api('check_permissions')).then(function (r) { show(t('DIAG.PERMISSIONS'), r.checks); });
      }),
      btn(t('DIAG.TLS'), function (e) {
        run(e.target, api('check_tls')).then(function (r) {
          var checks = [{ check: 'TLS', ok: r.tls ? r.ok : false, detail: r.error || r.warning || (r.protocol ? r.protocol + ', verified' + (r.note ? ' - ' + r.note : '') : '') }];
          if (r.certificate) {
            var c = r.certificate;
            checks.push({ check: 'certificate', ok: !c.expired, detail: 'CN=' + c.subject_cn + ', SAN=' + (c.subject_alt_names || []).join(' ') +
              ', issuer=' + c.issuer + (c.self_signed ? ' (self-signed)' : '') + ', valid until ' + c.not_after });
          }
          show(t('DIAG.TLS'), checks);
        });
      }),
      token,
      btn(t('DIAG.MCP_TEST'), function (e) {
        run(e.target, api('test_mcp', { token: token.value || undefined })).then(function (r) { show(t('DIAG.MCP_TEST'), r.checks); });
      })));
    root.appendChild(h('p', { class: 'imcp-hint' }, t('DIAG.PERMISSIONS_NOTE')));
    root.appendChild(out);

    var logCard = card(t('DIAG.LOG'));
    var count = select(['100', '200', '500', '1000'], '200');
    var pre = h('pre', { class: 'imcp-log' });
    function loadLog(button) {
      run(button, api('logs', { lines: Number(count.value) })).then(function (r) {
        pre.textContent = r.lines.join('\n') || '-';
        pre.scrollTop = pre.scrollHeight;
      });
    }
    logCard.body.appendChild(h('div', { class: 'imcp-actions' }, field(t('DIAG.LINES'), count),
      btn(t('COMMON.REFRESH'), function (e) { loadLog(e.target); })));
    logCard.body.appendChild(pre);
    root.appendChild(logCard);
    loadLog();
  }

  // ------------------------------------------------------------------ main
  var TABS = {
    dashboard: renderDashboard, database: renderDatabase, mcp: renderMcp,
    measurements: renderMeasurements, building: renderBuilding, diagnostics: renderDiagnostics
  };

  function renderTab() {
    var root = clear(content());
    (TABS[C.tab] || renderDashboard)(root);
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', renderTab);
  } else {
    renderTab();
  }
}());
