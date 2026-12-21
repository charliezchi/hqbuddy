`include "../include/inc_demo.v"

module demo_top(
    input  wire         CLK_IN,         
    //## SWD interface
    input  wire         SWD_CLK,        
    inout  wire         SWD_IO,         
    //## GPIO interface
    inout  wire         LED2, 
    inout  wire         LED3,
    //## UART0 interface
    input  wire         UART0_RX,        
    output wire         UART0_TX,        
    //## External interrupt interface
    input  wire         SWITCH2, 

    output reg          FPGA_LED,              
    //## External interrupt interface
    //## reset interface
    input  wire         RST_N  
);
 

// Define the 1Hz blink counter parameters (25MHz / 25e6 = 1 second)
parameter CLK_FREQ = 25_000_000;  // 25MHz system clock
parameter BLINK_FREQ = 1;         // 1Hz blink frequency
localparam COUNT_MAX = CLK_FREQ / (2 * BLINK_FREQ) - 1;

reg [24:0] counter;  // Counter (max count > 25e6)
// Counter logic
always @(posedge CLK_IN) begin
    if (!RST_N) begin
        counter <= 0;
        FPGA_LED <= 1'b0;   // LED off on reset
    end
    else if (counter == COUNT_MAX) begin
        counter <= 0;
        FPGA_LED <= ~FPGA_LED;  // Toggle LED state
    end
    else begin
        counter <= counter + 1;
    end
end
////////////////////////////////////////////////////
wire    EXTINT0;

key_debounce debounce_inst(
        .clk(CLK_IN),
        .rst_n(RST_N),
        .key_in(SWITCH2),
        .key_pulse(EXTINT0)  // Key press triggers the interrupt
    );

//core instance
cortexM3 mcu_inst(
    .CLK_IN             (CLK_IN      ),         
    .SWD_CLK            (SWD_CLK     ),        
    .SWD_IO             (SWD_IO      ),         
    .GPIO0              (LED2        ),
    .GPIO1              (LED3        ), 
    .UART0_RX           (UART0_RX    ),
    .UART0_TX           (UART0_TX    ),  
    .EXTINT0            (EXTINT0     ),           
    .RST_N              (RST_N       )       
);
endmodule
