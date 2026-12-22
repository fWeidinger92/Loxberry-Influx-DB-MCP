<?php
require_once "loxberry_system.php";
require_once "loxberry_web.php";

$L = LBSystem::readlanguage("language.ini");
$tabs = [
    'dashboard' => 'NAV.DASHBOARD',
    'database' => 'NAV.DATABASE',
    'mcp' => 'NAV.MCP',
    'measurements' => 'NAV.MEASUREMENTS',
    'building' => 'NAV.BUILDING',
    'diagnostics' => 'NAV.DIAGNOSTICS',
];
$tab = isset($_GET['tab'], $tabs[$_GET['tab']]) ? $_GET['tab'] : 'dashboard';

$navbar = [];
$i = 1;
foreach ($tabs as $key => $label) {
    $navbar[$i] = ['Name' => $L[$label] ?? $label, 'URL' => 'index.php?tab=' . $key];
    if ($key === $tab) {
        $navbar[$i]['active'] = true;
    }
    $i++;
}

$version = LBSystem::pluginversion();
$asset = rawurlencode((string) $version);
LBWeb::lbheader(($L['COMMON.TITLE'] ?? 'InfluxDB MCP') . ' ' . htmlspecialchars((string) $version),
    'https://github.com/fWeidinger92/Loxberry-Influx-DB-MCP', '');
$config = [
    'tab' => $tab,
    'version' => $version,
    'lang' => $L,
];
?>
<link rel="stylesheet" href="css/app.css?v=<?= $asset ?>">
<div id="imcp" class="imcp" data-role="none">
  <div id="imcp-messages" aria-live="polite"></div>
  <div id="imcp-content"><p><?= htmlspecialchars($L['COMMON.LOADING'] ?? 'Loading...') ?></p></div>
</div>
<script>
window.IMCP = <?= json_encode($config, JSON_UNESCAPED_UNICODE | JSON_HEX_TAG | JSON_HEX_AMP | JSON_HEX_APOS | JSON_HEX_QUOT) ?>;
</script>
<script src="js/app.js?v=<?= $asset ?>"></script>
<?php
LBWeb::lbfooter();
