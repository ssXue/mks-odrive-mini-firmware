#pragma once

#include <cstddef>
#include <cstdint>
#include <cassert>

struct SPI_InitTypeDef {
    unsigned Mode, Direction, DataSize, CLKPolarity, CLKPhase, NSS, BaudRatePrescaler;
    unsigned FirstBit, TIMode, CRCCalculation, CRCPolynomial;
};
enum HAL_StatusTypeDef { HAL_OK, HAL_BUSY, HAL_ERROR };
enum { HAL_DMA_STATE_READY, HAL_DMA_STATE_BUSY, HAL_DMA_STATE_ABORT };
enum { HAL_DMA_ERROR_NONE, HAL_DMA_ERROR_TE };
enum { SPI_CR2_TXDMAEN = 1, SPI_CR2_RXDMAEN = 2 };
struct DMA_HandleTypeDef {
    unsigned State = HAL_DMA_STATE_READY, ErrorCode = HAL_DMA_ERROR_NONE;
};
struct SPI_TypeDef { unsigned CR2 = 0; };
struct SPI_HandleTypeDef {
    SPI_InitTypeDef Init{};
    SPI_TypeDef* Instance;
    DMA_HandleTypeDef* hdmatx;
    DMA_HandleTypeDef* hdmarx;
};
#define CLEAR_BIT(reg, mask) ((reg) &= ~(mask))
#define __HAL_SPI_ENABLE(spi) ((void)(spi))

// Mirror the single-core interrupt mask and verify that starts and user
// callbacks run with interrupts enabled.
inline unsigned critical_depth = 0;
struct CriticalSection {
    CriticalSection() { ++critical_depth; }
    ~CriticalSection() { --critical_depth; }
    explicit operator bool() const { return true; }
};
#define CRITICAL_SECTION() if (CriticalSection in_critical{})

class Stm32Gpio {
public:
    bool* state = nullptr;
    void write(bool high) const { if (state) *state = high; }
};

HAL_StatusTypeDef HAL_SPI_DeInit(SPI_HandleTypeDef*);
HAL_StatusTypeDef HAL_SPI_Init(SPI_HandleTypeDef*);
HAL_StatusTypeDef HAL_SPI_Transmit_DMA(SPI_HandleTypeDef*, uint8_t*, uint16_t);
HAL_StatusTypeDef HAL_SPI_Receive_DMA(SPI_HandleTypeDef*, uint8_t*, uint16_t);
HAL_StatusTypeDef HAL_SPI_TransmitReceive_DMA(SPI_HandleTypeDef*, uint8_t*, uint8_t*, uint16_t);
void HAL_DMA_IRQHandler(DMA_HandleTypeDef*);
HAL_StatusTypeDef HAL_DMA_Abort_IT(DMA_HandleTypeDef*);
