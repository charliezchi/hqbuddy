`timescale 1ns / 1ps
// Tiny_SoC minimal netlist-level simulation TB (used by hqbuddy -tinysoc sim --tb; can also be run manually)
// Key points:
//   - Instantiate the Tiny_SoC netlist top (instance name dut); keep JTAG/UART idle high
//   - Gate-level simulation must instantiate xsGSR/xsPWR (fixed instance names; primitive models reference them by hierarchy name)
//   - Built-in UART frame decoder: bit period TB_BITP can be overridden with vsim -gTB_BITP=<ns>
//     default 2240ns = 50MHz system clock + DividerFactor=13 + 8 data bits
//     (baud rate = clk/((div+1)*(DL+1)), dl=7 means 8 data bits)
module tb_tinysoc;
    parameter TB_BITP = 2240;  // ns, UART bit period

    reg         io_sys_clk = 1'b0;
    reg         io_asyncReset = 1'b1;
    reg         io_jtag_tms = 1'b1;
    reg         io_jtag_tdi = 1'b0;
    reg         io_jtag_tck = 1'b0;
    reg         io_uart0_rxd = 1'b1;   // UART idle state
    wire        io_jtag_tdo;
    wire        io_uart0_txd;

    // 50 MHz system clock (20ns); update TB_BITP if the clock frequency changes
    always #10 io_sys_clk = ~io_sys_clk;

    xsIP_Tiny_SoC dut (
        .io_sys_clk    (io_sys_clk),
        .io_asyncReset (io_asyncReset),
        .io_jtag_tms   (io_jtag_tms),
        .io_jtag_tdi   (io_jtag_tdi),
        .io_jtag_tdo   (io_jtag_tdo),
        .io_jtag_tck   (io_jtag_tck),
        .io_uart0_txd  (io_uart0_txd),
        .io_uart0_rxd  (io_uart0_rxd)
    );

    // Reset: active high, held for 300ns (>16 cycles) then released
    initial begin
        #300 io_asyncReset = 1'b0;
    end

    // Required for gate-level simulation: global set/reset and power-up primitives
    xsGSR xsGSR_INST (.GSR(1'b1));
    xsPWR xsPWR_INST (.PUR(1'b1));

    // UART frame decoder: after the start bit falling edge, sample 8 data bits at TB_BITP intervals
    reg [7:0] rx_byte;
    integer bi;
    always @(negedge io_uart0_txd) begin
        #(TB_BITP * 3 / 2);  // skip to the center of the first data bit
        for (bi = 0; bi < 8; bi = bi + 1) begin
            rx_byte[bi] = io_uart0_txd;
            #(TB_BITP);
        end
        $display("[%0t] UART RX decoded: 0x%02h", $time, rx_byte);
    end

    initial begin
        $display("=== Tiny_SoC netlist sim start ===");
        #3_000_000;  // 3ms timeout fallback
        $display("=== sim end (timeout) ===");
        $finish;
    end
endmodule
