package adapter

import (
	"context"
	"encoding/json"
	"fmt"
	"net/url"
	"strings"

	"github.com/NovaWorks/zcard-next/server/internal/mods/payment/port"
)

const (
	ManualQRDriver       = "manual_qr"
	manualQRImage        = "/wechat-pay-qr.jpg"
	manualQRInstructions = "请使用微信扫描下方二维码付款，转账时请务必备注订单号，付款后等待客服核销发货。"
)

type ManualQRAdapter struct{}

func NewManualQR() *ManualQRAdapter { return &ManualQRAdapter{} }

func (*ManualQRAdapter) Type() string { return ManualQRDriver }

func (*ManualQRAdapter) Meta() port.DriverMeta {
	return port.DriverMeta{
		Name: "微信扫码收款（人工核销）", Icon: "wechat",
		Description: "顾客扫码转账，管理员在订单详情核对微信到账后确认收款。仅用于商品购买。",
	}
}

func (*ManualQRAdapter) ConfigFields() []port.ConfigField {
	return []port.ConfigField{
		{Key: "qr_image_url", Label: "收款码图片地址", Type: "text", Default: manualQRImage, Placeholder: manualQRImage},
		{Key: "instructions", Label: "付款说明", Type: "textarea", Default: manualQRInstructions, Placeholder: manualQRInstructions},
	}
}

type manualQRConfig struct {
	ImageURL     string `json:"qr_image_url"`
	Instructions string `json:"instructions"`
}

func parseManualQRConfig(raw json.RawMessage) (manualQRConfig, error) {
	var cfg manualQRConfig
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &cfg); err != nil {
			return cfg, err
		}
	}
	cfg.ImageURL = strings.TrimSpace(cfg.ImageURL)
	if cfg.ImageURL == "" {
		cfg.ImageURL = manualQRImage
	}
	cfg.Instructions = strings.TrimSpace(cfg.Instructions)
	if cfg.Instructions == "" {
		cfg.Instructions = manualQRInstructions
	}
	u, err := url.Parse(cfg.ImageURL)
	if err != nil || strings.Contains(cfg.ImageURL, "\\") ||
		!(u.Scheme == "" && u.Host == "" && strings.HasPrefix(cfg.ImageURL, "/") && !strings.HasPrefix(cfg.ImageURL, "//") ||
			(u.Scheme == "https" || u.Scheme == "http") && u.Hostname() != "" && u.User == nil) {
		return cfg, fmt.Errorf("qr_image_url 必须是站内绝对路径或 HTTP(S) 图片地址")
	}
	return cfg, nil
}

func (*ManualQRAdapter) ValidateConfig(raw json.RawMessage) error {
	_, err := parseManualQRConfig(raw)
	return err
}

func (*ManualQRAdapter) CreatePayment(_ context.Context, req port.CreatePaymentRequest) (*port.RedirectInfo, error) {
	cfg, err := parseManualQRConfig(req.Config)
	if err != nil {
		return nil, err
	}
	return &port.RedirectInfo{Type: "qrcode", Payload: jsonMust(cfg), Deadline: req.Deadline}, nil
}
