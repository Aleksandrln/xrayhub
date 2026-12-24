package main

import (
	"net/netip"
	"syscall"

	"github.com/sagernet/sing-box/adapter"
	"github.com/sagernet/sing-box/option"
	N "github.com/sagernet/sing/common/network"
)

// platform подменяет в sing-box только поиск программы соединения, остальное — как без платформы. Методы, до которых
// sing-box при таких Use* не доходит, остаются у вложенного nil; новые Use* ловит TestPlatformAnswersEverything.
type platform struct {
	adapter.PlatformInterface
	tunAddresses []netip.Addr
}

func (p *platform) Initialize(adapter.NetworkManager) error { return nil }

// MyInterfaceAddress — адреса TUN. Программа ищется только у соединений с адресов этого компьютера, а в список
// интерфейсов sing-box адрес TUN попадает с задержкой: первые соединения остались бы без программы.
func (p *platform) MyInterfaceAddress() []netip.Addr { return p.tunAddresses }

func (p *platform) UsePlatformConnectionOwnerFinder() bool { return true }

// FindConnectionOwner вызывается и из потока, разбирающего пакеты: только PID и путь, предки — в router.
func (p *platform) FindConnectionOwner(r *adapter.FindConnectionOwnerRequest) (*adapter.ConnectionOwner, error) {
	source, err := netip.ParseAddr(r.SourceAddress)
	if err != nil {
		return nil, err
	}
	network := N.NetworkTCP
	if r.IpProtocol == syscall.IPPROTO_UDP {
		network = N.NetworkUDP
	}
	pid, err := findPid(network, netip.AddrPortFrom(source, uint16(r.SourcePort)))
	if err != nil {
		return nil, err
	}
	owner := &adapter.ConnectionOwner{ProcessID: pid, UserId: -1}
	if i, ok := queryProcess(pid); ok {
		owner.ProcessPath = i.path
	}
	return owner, nil
}

func (p *platform) UsePlatformAutoDetectInterfaceControl() bool            { return false }
func (p *platform) UsePlatformInterface() bool                             { return false }
func (p *platform) ProcessPlatformOptions(option.TunPlatformOptions) error { return nil }
func (p *platform) UsePlatformDefaultInterfaceMonitor() bool               { return false }
func (p *platform) UsePlatformNetworkInterfaces() bool                     { return false }
func (p *platform) UnderNetworkExtension() bool                            { return false }
func (p *platform) NetworkExtensionIncludeAllNetworks() bool               { return false }
func (p *platform) ClearDNSCache()                                         {}
func (p *platform) UsePlatformWIFIMonitor() bool                           { return false }
func (p *platform) UsePlatformNotification() bool                          { return false }
func (p *platform) UsePlatformNeighborResolver() bool                      { return false }
func (p *platform) UsePlatformShell() bool                                 { return false }
func (p *platform) UsePlatformBridge() bool                                { return false }
