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
    //## SPI0 interface
    output wire         SPI0_SCK_OUT,           
    output wire         SPI0_SEL_OUT,           
    inout wire [3:0]    SPI0_DATA,  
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

//core instance
cortexM3 mcu_inst(
    .CLK_IN             (CLK_IN      ),         
    .SWD_CLK            (SWD_CLK     ),        
    .SWD_IO             (SWD_IO      ),         
    .GPIO0              (LED2        ),
    .GPIO1              (LED3        ),
    .SPI0_SCK_OUT       (SPI0_SCK_OUT), 
    .SPI0_SEL_OUT       (SPI0_SEL_OUT), 
    .SPI0_DATA          (SPI0_DATA   ),    
    .UART0_RX           (UART0_RX    ),
    .UART0_TX           (UART0_TX    ),     
    .RST_N              (RST_N       )       
);
endmodule
