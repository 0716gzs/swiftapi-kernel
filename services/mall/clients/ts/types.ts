// AUTO-GENERATED from /openapi.json — do not edit by hand.
// API: mall API v0.1.0

export interface DailySalesPoint {
  day: string;
  orders: number;
  revenue_cents: number;
}

export interface DailySalesReport {
  days: DailySalesPoint[];
  total_orders: number;
  total_revenue_cents: number;
}

export interface FieldError {
  loc: (string | number)[];
  msg: string;
  type: string;
}

export interface OrderCancel {
  reason?: string | null;
}

export interface OrderCreate {
  items: OrderItemIn[];
  remark?: string | null;
}

export interface OrderDetailOut {
  id: string;
  order_no: string;
  customer_id: string;
  status: OrderStatus;
  total_cents: number;
  item_count: number;
  remark: string | null;
  tracking_no: string | null;
  cancel_reason: string | null;
  paid_at: string | null;
  shipped_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
  items?: OrderItemOut[];
}

export interface OrderItemIn {
  product_id: string;
  quantity: number;
}

export interface OrderItemOut {
  id: string;
  product_id: string;
  sku: string;
  name: string;
  unit_price_cents: number;
  quantity: number;
  subtotal_cents: number;
}

export interface OrderOut {
  id: string;
  order_no: string;
  customer_id: string;
  status: OrderStatus;
  total_cents: number;
  item_count: number;
  remark: string | null;
  tracking_no: string | null;
  cancel_reason: string | null;
  paid_at: string | null;
  shipped_at: string | null;
  completed_at: string | null;
  cancelled_at: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface OrderShip {
  tracking_no?: string | null;
}

export interface OrderStatus {
}

export interface Page_OrderOut {
  items: OrderOut[];
  total: number;
  limit: number;
  offset: number;
}

export interface Page_ProductOut {
  items: ProductOut[];
  total: number;
  limit: number;
  offset: number;
}

export interface ProblemDetail {
  type: string;
  title: string;
  status: number;
  code: string;
  detail: string;
  instance?: string | null;
  trace_id?: string | null;
  errors?: FieldError[] | null;
}

export interface ProductCreate {
  sku: string;
  name: string;
  description?: string | null;
  price_cents: number;
  stock?: number;
  status?: ProductStatus;
}

export interface ProductOut {
  id: string;
  sku: string;
  name: string;
  description: string | null;
  price_cents: number;
  stock: number;
  status: ProductStatus;
  image_url: string | null;
  version: number;
  created_at: string;
  updated_at: string;
}

export interface ProductStats {
  draft?: number;
  on_sale?: number;
  off_sale?: number;
}

export interface ProductStatus {
}

export interface ProductStockAdjust {
  delta: number;
  reason?: string | null;
}

export interface ProductUpdate {
  name?: string | null;
  description?: string | null;
  price_cents?: number | null;
  image_url?: string | null;
  version?: number | null;
}

export interface ApiOperations {
  "catalog.ping": {
    method: "GET";
    path: "/api/v1/catalog/ping";
  };
  "catalog.list_products": {
    method: "GET";
    path: "/api/v1/catalog/products";
    response: Page_ProductOut;
  };
  "catalog.create_product": {
    method: "POST";
    path: "/api/v1/catalog/products";
    body: ProductCreate;
    response: ProductOut;
  };
  "catalog.product_stats": {
    method: "GET";
    path: "/api/v1/catalog/products/stats";
    response: ProductStats;
  };
  "catalog.delete_product": {
    method: "DELETE";
    path: "/api/v1/catalog/products/{product_id}";
  };
  "catalog.get_product": {
    method: "GET";
    path: "/api/v1/catalog/products/{product_id}";
    response: ProductOut;
  };
  "catalog.update_product": {
    method: "PATCH";
    path: "/api/v1/catalog/products/{product_id}";
    body: ProductUpdate;
    response: ProductOut;
  };
  "catalog.adjust_stock": {
    method: "POST";
    path: "/api/v1/catalog/products/{product_id}/adjust-stock";
    body: ProductStockAdjust;
    response: ProductOut;
  };
  "catalog.off_sale_product": {
    method: "POST";
    path: "/api/v1/catalog/products/{product_id}/off-sale";
    response: ProductOut;
  };
  "catalog.publish_product": {
    method: "POST";
    path: "/api/v1/catalog/products/{product_id}/publish";
    response: ProductOut;
  };
  "sales.list_orders": {
    method: "GET";
    path: "/api/v1/sales/orders";
    response: Page_OrderOut;
  };
  "sales.create_order": {
    method: "POST";
    path: "/api/v1/sales/orders";
    body: OrderCreate;
    response: OrderDetailOut;
  };
  "sales.get_order": {
    method: "GET";
    path: "/api/v1/sales/orders/{order_id}";
    response: OrderDetailOut;
  };
  "sales.cancel_order": {
    method: "POST";
    path: "/api/v1/sales/orders/{order_id}/cancel";
    body: OrderCancel;
    response: OrderOut;
  };
  "sales.complete_order": {
    method: "POST";
    path: "/api/v1/sales/orders/{order_id}/complete";
    response: OrderOut;
  };
  "sales.pay_order": {
    method: "POST";
    path: "/api/v1/sales/orders/{order_id}/pay";
    response: OrderOut;
  };
  "sales.ship_order": {
    method: "POST";
    path: "/api/v1/sales/orders/{order_id}/ship";
    body: OrderShip;
    response: OrderOut;
  };
  "sales.ping": {
    method: "GET";
    path: "/api/v1/sales/ping";
  };
  "sales.daily_sales": {
    method: "GET";
    path: "/api/v1/sales/reports/daily";
    response: DailySalesReport;
  };
  "system.version": {
    method: "GET";
    path: "/version";
  };
}
