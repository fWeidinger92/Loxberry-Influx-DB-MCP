<?php
// JSON endpoint used by js/app.js. Protected by LoxBerry admin authentication (htmlauth).
require_once __DIR__ . '/lib.php';

$problem = imcp_check_request();
if ($problem !== null) {
    imcp_json_response(['ok' => false, 'error' => $problem], 403);
    exit;
}
$action = $_GET['action'] ?? '';
if (!array_key_exists($action, IMCP_ACTIONS)) {
    imcp_json_response(['ok' => false, 'error' => 'Unknown action'], 400);
    exit;
}
$raw = file_get_contents('php://input', false, null, 0, 6 * 1024 * 1024);
$raw = ($raw === '' || $raw === false) ? '{}' : $raw;
$decoded = json_decode($raw);
if (!($decoded instanceof stdClass)) {
    imcp_json_response(['ok' => false, 'error' => 'Invalid JSON'], 400);
    exit;
}
[$command, $timeout] = IMCP_ACTIONS[$action];
@set_time_limit($timeout + 15);
imcp_json_response(imcp_cli($command, $raw, $timeout));
