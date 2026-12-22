<?php
// Minimal stand-in for LoxBerry's loxberry_system.php - ONLY for local UI development/testing.
// Never shipped in the plugin package (tools/ is excluded from the ZIP).
$home = getenv('DEV_LBHOMEDIR') ?: '/opt/loxberry';
define('LBHOMEDIR', $home);
define('LBPPLUGINDIR', 'influxdbmcp');
define('LBPHTMLAUTHDIR', LBHOMEDIR . '/webfrontend/htmlauth/plugins/influxdbmcp');
define('LBPTEMPLATEDIR', LBHOMEDIR . '/templates/plugins/influxdbmcp');
define('LBPDATADIR', LBHOMEDIR . '/data/plugins/influxdbmcp');
define('LBPLOGDIR', LBHOMEDIR . '/log/plugins/influxdbmcp');
define('LBPCONFIGDIR', LBHOMEDIR . '/config/plugins/influxdbmcp');
define('LBPBINDIR', LBHOMEDIR . '/bin/plugins/influxdbmcp');

class LBSystem
{
    public static function lblanguage()
    {
        return isset($_GET['lang']) ? substr($_GET['lang'], 0, 2) : (getenv('DEV_LANG') ?: 'de');
    }

    public static function readlanguage($file = 'language.ini')
    {
        $lang = [];
        foreach ([self::lblanguage(), 'en'] as $l) {
            $path = LBPTEMPLATEDIR . '/lang/' . str_replace('.ini', "_$l.ini", $file);
            if (!is_file($path)) {
                continue;
            }
            $section = 'default';
            foreach (file($path) as $line) {
                $line = trim($line);
                if ($line === '' || in_array($line[0], ['#', ';', '/'], true)) {
                    continue;
                }
                if ($line[0] === '[') {
                    $section = substr($line, 1, strpos($line, ']') - 1);
                    continue;
                }
                [$k, $v] = array_map('trim', explode('=', $line, 2));
                if (strlen($v) > 1 && $v[0] === '"' && substr($v, -1) === '"') {
                    $v = substr($v, 1, -1);
                }
                if (!isset($lang["$section.$k"])) {
                    $lang["$section.$k"] = $v;
                }
            }
        }
        return $lang;
    }

    public static function pluginversion()
    {
        $cfg = @parse_ini_file(getenv('DEV_PLUGIN_CFG') ?: '', true, INI_SCANNER_RAW);
        return $cfg['PLUGIN']['VERSION'] ?? 'dev';
    }
}
