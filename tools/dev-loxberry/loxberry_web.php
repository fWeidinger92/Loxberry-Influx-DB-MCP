<?php
// Minimal stand-in for LoxBerry's loxberry_web.php - ONLY for local UI development/testing.
require_once 'loxberry_system.php';

class LBWeb
{
    public static function lbheader($title = '', $helpurl = '', $helptemplate = '')
    {
        global $navbar;
        echo "<!DOCTYPE html><html><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'>";
        echo '<title>' . htmlspecialchars($title) . '</title>';
        echo "<style>body{font-family:sans-serif;margin:0;background:#f0f2f5}.lbhead{background:#6dac20;color:#fff;padding:10px 16px;font-size:20px}"
            . ".lbnav{display:flex;flex-wrap:wrap;background:#e8e8e8}.lbnav a{padding:10px 14px;color:#333;text-decoration:none}"
            . ".lbnav a.active{background:#fff;font-weight:bold}.lbmain{padding:12px}</style></head><body>";
        echo "<div class='lbhead'>LoxBerry (dev stub) - " . htmlspecialchars($title) . '</div><nav class="lbnav">';
        foreach ($navbar ?? [] as $item) {
            echo '<a href="' . htmlspecialchars($item['URL']) . '"' . (!empty($item['active']) ? ' class="active"' : '') . '>'
                . htmlspecialchars($item['Name']) . '</a>';
        }
        echo "</nav><div class='lbmain'>";
    }

    public static function lbfooter()
    {
        echo '</div></body></html>';
    }
}
