package main

import (
	"cmp"
	"fmt"
	"net/netip"
	"slices"
	"strconv"
	"strings"
)

const (
	actionDirect = "direct"
	actionBlock  = "block"
	actionGroup  = "group"
)

// Reason — почему соединение попало в правило.
const (
	reasonProtect = "protect" // ядро XrayHub: всегда напрямую
	reasonSite    = "site"    // адрес, сеть, порт
	reasonExe     = "exe"     // имя или путь exe
	reasonFolder  = "folder"  // папка
	reasonChild   = "child"   // правило предка
	reasonOthers  = "others"
)

type target struct {
	Action string `json:"action"`
	Group  string `json:"group,omitempty"`
}

// ruleSpec — правило из команды apply: либо программы (Apps), либо адреса и сети (остальные условия через И).
type ruleSpec struct {
	ID       string   `json:"id"`
	Apps     []string `json:"apps"`     // «имя.exe», полный путь или папка — с разделителем на конце
	Children bool     `json:"children"` // и потомкам без своего правила
	Override bool     `json:"override"` // вместе с Children: и потомкам со своим правилом
	Domains  []string `json:"domains"`  // «a.com» — домен и поддомены, «.a.com» — только поддомены
	CIDRs    []string `json:"cidrs"`
	Ports    []string `json:"ports"` // «443», «8000:9000», «:1024», «1024:»
	target
}

type portRange struct{ lo, hi uint16 }

type siteRule struct {
	*ruleSpec
	domains map[string]bool // в нижнем регистре
	nets    []netip.Prefix
	ports   []portRange
}

type folder struct {
	prefix string
	rule   *ruleSpec
}

// ruleSet — правила в виде для поиска. Адреса и сети — по порядку, раньше программ. У программы: exe важнее папки,
// вложенная папка важнее внешней, при равенстве — первое правило.
type ruleSet struct {
	sites   []siteRule
	exes    map[string]*ruleSpec // имя или путь
	folders []folder
	protect map[string]bool
	others  target

	inherit  bool // есть правило с Children
	override bool // есть правило с Children и Override
}

type verdict struct {
	target
	Rule   string
	Reason string
	By     string // reasonChild: exe предка
}

// why — причина для лога.
func (v verdict) why() string {
	switch v.Reason {
	case reasonProtect:
		return "ядро XrayHub"
	case reasonSite:
		return "правило адресов и сетей"
	case reasonExe:
		return "своё правило"
	case reasonFolder:
		return "правило папки"
	case reasonChild:
		return "правило " + exeName(normPath(v.By))
	case reasonOthers:
		return "«Все остальные»"
	}
	return "правил ещё нет"
}

// normPath — путь для сравнения: регистр и вид разделителя в Windows не важны.
func normPath(p string) string {
	p = strings.ToLower(strings.ReplaceAll(strings.Trim(strings.TrimSpace(p), `"`), "/", `\`))
	return strings.TrimPrefix(p, `\\?\`)
}

func exeName(norm string) string { return norm[strings.LastIndexByte(norm, '\\')+1:] }

func parsePort(s string, empty uint16) (uint16, error) {
	if s == "" {
		return empty, nil
	}
	n, err := strconv.ParseUint(s, 10, 16)
	if err != nil || n == 0 {
		return 0, fmt.Errorf("порт %q", s)
	}
	return uint16(n), nil
}

func parseSite(r *ruleSpec) (siteRule, error) {
	out := siteRule{ruleSpec: r, domains: map[string]bool{}}
	for _, d := range r.Domains {
		out.domains[strings.ToLower(d)] = true
	}
	for _, c := range r.CIDRs {
		p, err := netip.ParsePrefix(c)
		if err != nil {
			a, addrErr := netip.ParseAddr(c)
			if addrErr != nil {
				return out, fmt.Errorf("адрес %q", c)
			}
			p = netip.PrefixFrom(a, a.BitLen())
		}
		out.nets = append(out.nets, p.Masked())
	}
	for _, s := range r.Ports {
		from, to, isRange := strings.Cut(s, ":")
		lo, err := parsePort(from, 1)
		if err != nil {
			return out, err
		}
		hi := lo
		if isRange {
			if hi, err = parsePort(to, 65535); err != nil {
				return out, err
			}
		}
		if s == "" || s == ":" || lo > hi {
			return out, fmt.Errorf("порты %q", s)
		}
		out.ports = append(out.ports, portRange{lo, hi})
	}
	return out, nil
}

func checkTarget(t target) error {
	switch t.Action {
	case actionDirect, actionBlock:
		return nil
	case actionGroup:
		if t.Group != "" {
			return nil
		}
	}
	return fmt.Errorf("цель %+v", t)
}

func compileRules(specs []ruleSpec, protect []string, others target) (*ruleSet, error) {
	if err := checkTarget(others); err != nil {
		return nil, fmt.Errorf("others: %w", err)
	}
	s := &ruleSet{exes: map[string]*ruleSpec{}, protect: map[string]bool{}, others: others}
	for _, p := range protect {
		norm := normPath(p)
		if norm == "" { // иначе напрямую шли бы все программы с неизвестным путём
			return nil, fmt.Errorf("protect: пустая программа")
		}
		s.protect[norm] = true
	}
	for i := range specs {
		r := &specs[i]
		site := len(r.Domains)+len(r.CIDRs)+len(r.Ports) > 0
		if err := checkTarget(r.target); err != nil {
			return nil, fmt.Errorf("правило %s: %w", r.ID, err)
		}
		if site == (len(r.Apps) > 0) {
			return nil, fmt.Errorf("правило %s: нужны либо программы, либо адреса", r.ID)
		}
		if site {
			parsed, err := parseSite(r)
			if err != nil {
				return nil, fmt.Errorf("правило %s: %w", r.ID, err)
			}
			s.sites = append(s.sites, parsed)
			continue
		}
		s.inherit = s.inherit || r.Children
		s.override = s.override || r.Children && r.Override
		for _, a := range r.Apps {
			key := normPath(a)
			if key == "" {
				return nil, fmt.Errorf("правило %s: пустая программа", r.ID)
			}
			if strings.HasSuffix(key, `\`) {
				s.folders = append(s.folders, folder{key, r})
			} else if s.exes[key] == nil {
				s.exes[key] = r
			}
		}
	}
	slices.SortStableFunc(s.folders, func(a, b folder) int { return len(b.prefix) - len(a.prefix) })
	return s, nil
}

// domainMatches ищет host и его родительские домены: длина списка в правиле на время не влияет.
func domainMatches(domains map[string]bool, host string) bool {
	for host != "" && !domains[host] {
		dot := strings.IndexByte(host[1:], '.') + 1 // «a.b.c» → «.b.c» → «b.c» → …
		switch {
		case host[0] == '.':
			host = host[1:]
		case dot == 0:
			return false
		default:
			host = host[dot:]
		}
	}
	return host != ""
}

func (r *siteRule) matches(host string, dst netip.AddrPort) bool {
	if len(r.domains) > 0 && !domainMatches(r.domains, host) {
		return false
	}
	if len(r.nets) > 0 && !slices.ContainsFunc(r.nets, func(p netip.Prefix) bool { return p.Contains(dst.Addr()) }) {
		return false
	}
	return len(r.ports) == 0 || slices.ContainsFunc(r.ports, func(p portRange) bool {
		return p.lo <= dst.Port() && dst.Port() <= p.hi
	})
}

// own — правило самой программы, без предков.
func (s *ruleSet) own(norm string) (r *ruleSpec, reason string) {
	if norm == "" {
		return nil, ""
	}
	if r = cmp.Or(s.exes[norm], s.exes[exeName(norm)]); r != nil {
		return r, reasonExe
	}
	for _, f := range s.folders {
		if strings.HasPrefix(norm, f.prefix) {
			return f.rule, reasonFolder
		}
	}
	return nil, ""
}

// decide — куда идёт соединение. chain — пути exe от самой программы к предкам (пусто — программа не найдена),
// host — домен или "", dst — адрес (у домена — недействительный) и порт.
func (s *ruleSet) decide(chain []string, host string, dst netip.AddrPort) verdict {
	v, _ := s.route(chain, host, dst)
	return v
}

// route — то же; final — предки, которых в chain ещё нет, ничего не изменят.
func (s *ruleSet) route(chain []string, host string, dst netip.AddrPort) (v verdict, final bool) {
	if len(chain) > 0 {
		if norm := normPath(chain[0]); s.protect[norm] || s.protect[exeName(norm)] {
			return verdict{target: target{Action: actionDirect}, Reason: reasonProtect}, true
		}
	}
	host = strings.ToLower(strings.TrimSuffix(host, "."))
	for i := range s.sites {
		if s.sites[i].matches(host, dst) {
			return verdict{target: s.sites[i].target, Rule: s.sites[i].ID, Reason: reasonSite}, true
		}
	}
	v = verdict{target: s.others, Rule: reasonOthers, Reason: reasonOthers}
	found := false // решает ближайшее правило с Override, нет такого — просто ближайшее
	for i, path := range chain {
		r, reason := s.own(normPath(path))
		switch {
		case r == nil:
			continue
		case i == 0:
			v = verdict{target: r.target, Rule: r.ID, Reason: reason}
		case r.Children && (!found || r.Override):
			v = verdict{target: r.target, Rule: r.ID, Reason: reasonChild, By: path}
		}
		if !s.override || r.Children && r.Override {
			return v, true
		}
		found = true
	}
	return v, !s.inherit
}
