<?php
// Helper functions shared by the plugin web pages.
require_once "loxberry_system.php";

const IMCP_ACTIONS = [
    // action => [cli command, timeout seconds]
    'status' => ['status', 30],
    'settings_get' => ['settings-get', 15],
    'settings_set' => ['settings-set', 15],
    'detect' => ['detect', 15],
    'test_connection' => ['test-connection', 40],
    'check_permissions' => ['check-permissions', 60],
    'check_tls' => ['check-tls', 40],
    'ca_upload' => ['ca-upload', 15],
    'ca_remove' => ['ca-remove', 15],
    'test_mcp' => ['test-mcp', 60],
    'token_list' => ['token-list', 15],
    'token_create' => ['token-create', 15],
    'token_revoke' => ['token-revoke', 15],
    'client_config' => ['client-config', 15],
    'scan' => ['scan', 240],
    'catalog_get' => ['catalog-get', 15],
    'catalog_save' => ['catalog-save', 15],
    'catalog_delete' => ['catalog-delete', 15],
    'catalog_set_status' => ['catalog-set-status', 15],
    'catalog_apply_suggestions' => ['catalog-apply-suggestions', 30],
    'catalog_export' => ['catalog-export', 15],
    'catalog_import' => ['catalog-import', 30],
    'sample_values' => ['sample-values', 40],
    'building_get' => ['building-get', 15],
    'building_save' => ['building-save', 15],
    'building_export' => ['building-export', 15],
    'building_import' => ['building-import', 15],
    'logs' => ['logs', 15],
    'service' => ['service', 60],
];

// Returns the backend's JSON document unchanged (string) or an error array.
function imcp_cli(string $command, string $inputJson, int $timeout)
{
    $python = LBPBINDIR . '/venv/bin/python';
    if (!is_executable($python)) {
        return ['ok' => false, 'error' => 'Python environment not found - please reinstall the plugin.'];
    }
    $env = [
        'LBHOMEDIR' => LBHOMEDIR,
        'INFLUXDBMCP_CONFIG_DIR' => LBPCONFIGDIR,
        'INFLUXDBMCP_STATE_DIR' => LBPDATADIR . '/state',
        'INFLUXDBMCP_LOG_DIR' => LBPLOGDIR,
        'PYTHONPATH' => LBPBINDIR,
        'PYTHONDONTWRITEBYTECODE' => '1',
        'PATH' => '/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin',
        'LANG' => 'C.UTF-8',
        'HOME' => sys_get_temp_dir(),
    ];
    $spec = [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']];
    // Array form: no shell is involved.
    $proc = proc_open([$python, '-m', 'influxdbmcp', $command], $spec, $pipes, LBPBINDIR, $env);
    if (!is_resource($proc)) {
        return ['ok' => false, 'error' => 'Could not start the plugin backend.'];
    }
    // Raw JSON is forwarded unchanged (decoding/re-encoding in PHP would turn {} into []).
    fwrite($pipes[0], $inputJson);
    fclose($pipes[0]);
    stream_set_blocking($pipes[1], false);
    stream_set_blocking($pipes[2], false);
    $out = '';
    $err = '';
    $deadline = microtime(true) + $timeout;
    while (true) {
        $read = [$pipes[1], $pipes[2]];
        $write = null;
        $except = null;
        if (@stream_select($read, $write, $except, 1) > 0) {
            foreach ($read as $r) {
                $chunk = fread($r, 65536);
                if ($r === $pipes[1]) {
                    $out .= $chunk;
                } else {
                    $err .= $chunk;
                }
            }
        }
        $status = proc_get_status($proc);
        if (!$status['running']) {
            $out .= stream_get_contents($pipes[1]);
            $err .= stream_get_contents($pipes[2]);
            break;
        }
        if (microtime(true) > $deadline) {
            proc_terminate($proc);
            fclose($pipes[1]);
            fclose($pipes[2]);
            proc_close($proc);
            return ['ok' => false, 'error' => "Timeout after {$timeout}s"];
        }
    }
    fclose($pipes[1]);
    fclose($pipes[2]);
    proc_close($proc);
    $data = json_decode($out);
    if (!($data instanceof stdClass)) {
        error_log('InfluxDB MCP backend error: ' . substr($err, -2000));
        $lines = array_values(array_filter(explode("\n", trim($err))));
        return ['ok' => false, 'error' => 'Backend error: ' . ($lines ? end($lines) : 'no output')];
    }
    return $out;
}

function imcp_json_response($data, int $status = 200): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('Cache-Control: no-store');
    header('X-Content-Type-Options: nosniff');
    echo is_string($data) ? $data : json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
}

// CSRF protection without sessions: require a custom header (cannot be sent cross-site without CORS,
// which this endpoint never grants) and, if present, a same-origin Origin header.
function imcp_check_request(): ?string
{
    if (($_SERVER['REQUEST_METHOD'] ?? '') !== 'POST') {
        return 'POST required';
    }
    if (($_SERVER['HTTP_X_REQUESTED_WITH'] ?? '') !== 'influxdbmcp') {
        return 'Missing request header';
    }
    if (stripos($_SERVER['CONTENT_TYPE'] ?? '', 'application/json') !== 0) {
        return 'JSON required';
    }
    $origin = $_SERVER['HTTP_ORIGIN'] ?? '';
    if ($origin !== '') {
        $originHost = parse_url($origin, PHP_URL_HOST);
        $host = preg_replace('/:\d+$/', '', $_SERVER['HTTP_HOST'] ?? '');
        $host = trim($host, '[]');
        if (!$originHost || strcasecmp(trim($originHost, '[]'), $host) !== 0) {
            return 'Cross-origin request rejected';
        }
    }
    return null;
}
