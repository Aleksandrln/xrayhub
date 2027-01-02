package main

import "slices"

// systemDNS — DNS-сервер local sing-box: Environment — адреса, которые он запомнил.
type systemDNS interface {
	Environment() []string
	Reset()
}

// refreshDNS — DNS в Windows уже другой: local перечитает адреса при следующем запросе, ответы прежнего сервера из
// кэша не берутся (адреса — часть ключа). Сравнение с запомненным, а не с прошлым событием: сразу после подключения
// к сети sing-box мог прочитать адреса раньше, чем их выдал DHCP.
func refreshDNS(now []string, local systemDNS) bool {
	if slices.Equal(now, local.Environment()) {
		return false
	}
	local.Reset()
	return true
}
