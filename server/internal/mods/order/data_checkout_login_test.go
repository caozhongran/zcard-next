package order

import (
	"context"
	"testing"

	storefrontv1 "github.com/NovaWorks/zcard-next/server/api/storefront/v1"
	"github.com/go-kratos/kratos/v3/errors"
)

func TestGuestCheckoutPolicyBeforeOrderFields(t *testing.T) {
	ctx := context.Background()
	for _, productType := range []string{"virtual", "physical"} {
		t.Run(productType, func(t *testing.T) {
			d, uc, _ := newIdemEnv(t)
			svc := NewStoreOrderService(uc, nil)
			req := &storefrontv1.CreateOrderRequest{Items: []*storefrontv1.OrderItemInput{{ProductId: 1, Quantity: 1}}}
			if productType == "physical" {
				d.Client.Product.UpdateOneID(1).SetGoodsType("physical").SetShippingCountries([]string{"US"}).ExecX(ctx)
				req.ShippingAddress = physicalAddress()
			}
			for _, call := range []func(context.Context, *storefrontv1.CreateOrderRequest) (*storefrontv1.CreateOrderReply, error){
				svc.QuoteOrder, svc.CreateOrder,
			} {
				uc.Settings = scopeSettings{"guest_checkout": "false"}
				if _, err := call(ctx, req); errors.Code(err) != 401 || errors.Reason(err) != "LOGIN_REQUIRED" {
					t.Fatalf("expected login before order field validation, got %v", err)
				}
				uc.Settings = scopeSettings{"guest_checkout": "true"}
				expected := "order.QUERY_PASSWORD_REQUIRED"
				if productType == "physical" {
					expected = "order.CONTACT_INVALID"
				}
				if _, err := call(ctx, req); errors.Code(err) != 400 || errors.Reason(err) != expected {
					t.Fatalf("expected guest field validation (%s), got %v", expected, err)
				}
			}
		})
	}
}

func TestCheckoutLoginExceptions(t *testing.T) {
	ctx := context.Background()
	uc := &OrderUsecase{Settings: scopeSettings{"guest_checkout": "false"}}
	if err := uc.checkCheckoutLogin(ctx, CreateOrderInput{UserID: 1}); err != nil {
		t.Fatalf("member checkout rejected: %v", err)
	}
	uc.Settings = nil
	if err := uc.checkCheckoutLogin(ctx, CreateOrderInput{UsePoints: true}); errors.Reason(mapOrderErr(err)) != "order.POINTS_LOGIN_REQUIRED" {
		t.Fatalf("expected login for points, got %v", err)
	}
	if err := uc.checkCheckoutLogin(ctx, CreateOrderInput{SMSQuoteID: "test"}); errors.Reason(mapOrderErr(err)) != "LOGIN_REQUIRED" {
		t.Fatalf("expected login for SMS quote, got %v", err)
	}
}
